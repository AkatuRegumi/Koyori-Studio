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
    DECISION_PROFILE_STACK_REVALIDATION_SCHEMA,
    DECISION_PROFILE_STACK_RESOURCE_TYPE,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.port_compatibility import port_allows_new_authoring_edge
from automation_studio.output_dispatch_final_admission import evaluate_output_dispatch_final_admission
from automation_studio.route_profile import ROUTE_PROFILE_RESOURCE_TYPE
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6j_contextual_decision_preissue_revalidation_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(*, frame_id: str = "frame:1", captured: float = 1.0, danger: bool = False, completed: tuple[str, ...] = ()) -> dict:
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": frame_id,
        "coordinate_space": "window_client",
        "observed_at_ms": int(round(captured * 1000.0)),
        "expires_at_ms": int(round(captured * 1000.0)) + 1000,
        "game_id": "fixture",
        "scene_id": "arena",
        "facts": {"danger": danger},
        "route_progress": {
            "route_id": "arena_route",
            "completed_waypoint_ids": list(completed),
            "blocked_waypoint_ids": [],
            "recovery_requested": False,
        },
        "entities": [],
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "materialization:fixture",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
                "captured_at_monotonic": captured,
            }
        },
    }


def _behavior() -> dict:
    return {
        "schema_version": "behavior_profile_v0_1",
        "profile_id": "behavior:danger",
        "display_name": "danger",
        "scope": {"game_id": "fixture", "scene_id": "arena"},
        "default_candidate_ttl_ms": 900,
        "candidate_rules": [
            {
                "rule_id": "danger",
                "conditions": [{"path": "facts.danger", "operator": "truthy"}],
                "candidate": {
                    "intent_kind": "semantic.evade",
                    "semantic_kind": "safety",
                    "priority": 100,
                    "utility": 0,
                    "payload": {"reason": "danger"},
                },
            }
        ],
    }


def _route() -> dict:
    return {
        "schema_version": "route_profile_v0_1",
        "profile_id": "route:arena",
        "display_name": "arena",
        "scope": {"game_id": "fixture", "scene_id": "arena"},
        "coordinate_space": "window_client",
        "default_candidate_ttl_ms": 1000,
        "routes": [
            {
                "route_id": "arena_route",
                "enabled": True,
                "priority": 10,
                "scope": {"scene_id": "arena"},
                "fallback_route_id": "",
                "recovery_waypoint_ids": [],
                "waypoints": [
                    {
                        "waypoint_id": "wp1",
                        "x": 300,
                        "y": 220,
                        "arrival_radius_px": 12,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 30,
                    },
                    {
                        "waypoint_id": "wp2",
                        "x": 420,
                        "y": 240,
                        "arrival_radius_px": 12,
                        "intent_kind": "semantic.move_to",
                        "semantic_kind": "navigation",
                        "priority": 30,
                    },
                ],
            }
        ],
    }


def _stack() -> dict:
    return {
        "schema_version": "decision_profile_stack_v0_1",
        "stack_id": "decision_profile_stack:layer6j",
        "display_name": "Layer6J",
        "scope": {"game_id": "fixture"},
        "selection_mode": "most_specific_per_kind",
        "profile_bindings": [
            {
                "binding_id": "behavior:danger",
                "profile_kind": "behavior_profile",
                "profile_resource_id": "behavior:danger",
                "scope": {"scene_id": "arena"},
                "priority": 10,
                "enabled": True,
            },
            {
                "binding_id": "route:arena",
                "profile_kind": "route_profile",
                "profile_resource_id": "route:arena",
                "scope": {"scene_id": "arena"},
                "priority": 10,
                "enabled": True,
            },
        ],
    }


def _project() -> BlueprintV2Project:
    resources = [
        BlueprintV2Resource("behavior:danger", BEHAVIOR_PROFILE_RESOURCE_TYPE, "danger", _behavior(), ""),
        BlueprintV2Resource("route:arena", ROUTE_PROFILE_RESOURCE_TYPE, "arena", _route(), ""),
        BlueprintV2Resource("decision_profile_stack:layer6j", DECISION_PROFILE_STACK_RESOURCE_TYPE, "stack", _stack(), ""),
    ]
    nodes = [
        BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
        BlueprintV2Node("scene", "orchestrator.scene_state_source", "Scene", Position(180, 0), {"source_id": "layer6j:scene", "required_fresh": True}),
        BlueprintV2Node("stack_resource", "resource.decision_profile_stack", "Stack", Position(360, 200), {"resource_id": "decision_profile_stack:layer6j"}),
        BlueprintV2Node("stack", "orchestrator.contextual_decision_profile_stack", "Context", Position(520, 0), {"now_ms": 1100}),
        BlueprintV2Node("arbiter", "orchestrator.intent_arbiter", "Arbiter", Position(760, 0), {"now_ms": 1100}),
        BlueprintV2Node(
            "admission",
            "orchestrator.intent_dispatch_admission",
            "Admission",
            Position(1000, 0),
            {
                "now_ms": 1100,
                "require_latest_priority_revalidation": True,
                "max_issue_source_frame_age_ms": 500.0,
                "max_revalidated_source_frame_age_ms": 800.0,
                "max_scene_observation_age_ms": 300.0,
                "max_target_revalidation_delta_px": 2.0,
            },
        ),
        BlueprintV2Node("done", "core.log", "Done", Position(1240, 0), {"message": "layer6j admitted"}),
        # Unreached dry-input branch exists only to prove the canonical authoring lineage:
        # admitted ActionTarget -> formal input -> Fresh Observation Barrier -> SceneState source.
        BlueprintV2Node("input", "input.mouse_click", "Dry Input", Position(1000, 260)),
        BlueprintV2Node("barrier", "perception.await_fresh_observation", "Fresh Barrier", Position(1240, 260)),
    ]
    edges = [
        BlueprintV2Edge("e0", "exec", "start", "success", "scene", "exec_in"),
        BlueprintV2Edge("e1", "exec", "scene", "success", "stack", "exec_in"),
        BlueprintV2Edge("e2", "exec", "stack", "success", "arbiter", "exec_in"),
        BlueprintV2Edge("e3", "exec", "arbiter", "selected", "admission", "exec_in"),
        BlueprintV2Edge("e4", "exec", "admission", "admitted", "done", "exec_in"),
        BlueprintV2Edge("d_scene_stack", "data", "scene", "scene_state", "stack", "scene_state"),
        BlueprintV2Edge("r_stack", "resource", "stack_resource", "decision_profile_stack", "stack", "decision_profile_stack"),
        BlueprintV2Edge("d_candidates", "data", "stack", "candidates", "arbiter", "candidates"),
        BlueprintV2Edge("d_stack_fresh", "data", "stack", "scene_fresh", "arbiter", "scene_fresh"),
        BlueprintV2Edge("d_scene_arbiter", "data", "scene", "scene_state", "arbiter", "scene_state"),
        BlueprintV2Edge("d_active", "data", "arbiter", "active_intent", "admission", "active_intent"),
        BlueprintV2Edge("d_revision", "data", "arbiter", "arbitration_revision", "admission", "arbitration_revision"),
        BlueprintV2Edge("d_scene_admission", "data", "scene", "scene_state", "admission", "scene_state"),
        BlueprintV2Edge("d_revalidation", "data", "stack", "revalidation_context", "admission", "decision_profile_revalidation_context"),
        BlueprintV2Edge("d_action_target", "data", "admission", "action_target", "input", "target"),
        BlueprintV2Edge("d_action_receipt", "data", "input", "action_receipt", "barrier", "action_receipt"),
        BlueprintV2Edge("d_barrier_reference", "data", "scene", "scene_state", "barrier", "reference_scene_state"),
        BlueprintV2Edge("e_input_barrier", "exec", "input", "success", "barrier", "exec_in"),
        BlueprintV2Edge("e_barrier_scene", "exec", "barrier", "success", "scene", "exec_in"),
    ]
    return BlueprintV2Project(
        name="Layer6J contextual decision exact pre-issue revalidation",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        settings={"real_input": False},
    )


def _run_action_target() -> dict:
    plan = compile_blueprint_v2_to_runtime_plan(_project(), default_registry())
    run = run_minimal_runtime_plan(plan, scene_state_provider=lambda **_: _scene())
    assert run.ok is True
    assert run.visited == ["start", "scene", "stack", "arbiter", "admission", "done"]
    assert run.data_outputs["arbiter"]["active_intent"]["intent_kind"] == "semantic.move_to"
    return run.data_outputs["admission"]["action_target"]


def test_decision_stack_revalidation_output_has_exact_product_consumer_and_guard_closes():
    registry = default_registry()
    stack = registry.get("orchestrator.contextual_decision_profile_stack")
    admission = registry.get("orchestrator.intent_dispatch_admission")
    outputs = {item.name: item for item in stack.outputs}
    inputs = {item.name: item for item in admission.inputs}
    assert outputs["revalidation_context"].port_type == "decision_profile_stack_revalidation_context"
    assert inputs["decision_profile_revalidation_context"].port_type == "decision_profile_stack_revalidation_context"
    assert port_allows_new_authoring_edge(outputs["revalidation_context"]) is True
    report = guard_node_specs(registry)
    assert not [item for item in report.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]


def test_unique_runner_materializes_route_waypoint_as_spatial_action_target_without_input():
    action_target = _run_action_target()
    assert action_target["schema_version"] == "action_target_v1"
    assert action_target["coordinate_space"] == "window_client"
    assert (action_target["x"], action_target["y"]) == (300, 220)
    meta = action_target["metadata"]
    assert meta["target_reference_kind"] == "spatial"
    assert meta["dynamic"] is False
    assert meta["target_waypoint_id"] == "wp1"
    assert meta["target_identity"] == ""
    assert meta["dispatch_final_admission"]["priority_revalidation"]["revalidation_context_kind"] == "decision_profile_stack"
    context = meta["dispatch_final_admission"]["priority_revalidation"]["revalidation_context"]
    assert context["schema_version"] == DECISION_PROFILE_STACK_REVALIDATION_SCHEMA
    assert context["real_input"] is False
    assert context["runner_authority"] is False
    assert context["input_authority"] is False


def test_exact_preissue_revalidation_keeps_same_route_waypoint_when_newer_scene_agrees():
    action_target = _run_action_target()
    latest = _scene(frame_id="frame:2", captured=1.10)
    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=1.12,
        latest_scene_state=latest,
    )
    assert result.admitted is True
    assert result.latest_scene_is_newer is True
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["selected_candidate_continuity_checked"] is True
    assert audit["selected_candidate_continuity_ok"] is True
    assert audit["latest_spatial_target_delta_px"] == 0.0
    assert audit["priority_revalidation_checked"] is True


def test_exact_preissue_revalidation_cancels_route_when_progress_moves_to_next_waypoint():
    action_target = _run_action_target()
    latest = _scene(frame_id="frame:2", captured=1.10, completed=("wp1",))
    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=1.12,
        latest_scene_state=latest,
    )
    assert result.admitted is False
    assert result.outcome == "cancelled_before_issue"
    assert result.reason == "selected_candidate_invalidated_at_issue"
    assert "route_waypoint:route:arena:arena_route:wp2" in str(result.diagnostics.get("latest_candidate_stable_keys", []))


def test_exact_preissue_revalidation_cancels_route_when_higher_priority_behavior_appears():
    action_target = _run_action_target()
    latest = _scene(frame_id="frame:2", captured=1.10, danger=True)
    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=1.12,
        latest_scene_state=latest,
    )
    assert result.admitted is False
    assert result.outcome == "cancelled_before_issue"
    assert result.reason == "higher_priority_candidate_available_at_issue"
    assert result.diagnostics["highest_latest_priority"] == 100
    assert any(item["intent_kind"] == "semantic.evade" for item in result.diagnostics["higher_priority_candidates"])


def test_spatial_target_fails_closed_without_decision_stack_revalidation():
    project = _project()
    project = deepcopy(project)
    project.edges = [edge for edge in project.edges if edge.id != "d_revalidation"]
    admission = next(node for node in project.nodes if node.id == "admission")
    admission.params["require_latest_priority_revalidation"] = False
    plan = compile_blueprint_v2_to_runtime_plan(project, default_registry())
    run = run_minimal_runtime_plan(plan, scene_state_provider=lambda **_: _scene())
    assert run.ok is True
    assert run.visited[-1] == "admission"
    result = run.data_outputs["admission"]["admission_result"]
    assert result["admitted"] is False
    assert result["reason"] == "spatial_target_requires_decision_profile_revalidation"
    assert result["real_input"] is False
