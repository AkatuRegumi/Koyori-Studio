from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.bounded_cycle_gate import advance_bounded_cycle_gate
from automation_studio.blueprint_v2 import load_blueprint_v2, validate_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO,
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
    resolve_saved_blueprint_execution_bounds,
    resolve_saved_blueprint_live_execution_request,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.visual_target_click_product_surface import (
    DEFAULT_COMPLETION_RGB,
    DEFAULT_REQUIRED_HITS,
    DEFAULT_TARGET_RGB,
    SURFACE_SCHEMA,
    SURFACE_TITLE,
    VisualTargetClickGroundTruth,
)


ROOT = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "visual_target_click_product_closure_v4332_hotfix9"
)
PARENT_PATH = ROOT / "root.blueprint_v2.json"
CHILD_PATH = ROOT / "modules" / "visual_target_click_closure.blueprint_v2.json"


def test_external_surface_ground_truth_is_local_terminal_evidence(tmp_path: Path) -> None:
    truth = VisualTargetClickGroundTruth(required_hits=2)
    truth.record_miss(pointer_x=3, pointer_y=4)
    truth.record_hit(
        target_index=0,
        pointer_x=110,
        pointer_y=80,
        center_x=100,
        center_y=75,
    )
    assert truth.completed is False
    truth.record_hit(
        target_index=1,
        pointer_x=50,
        pointer_y=40,
        center_x=50,
        center_y=40,
    )
    assert truth.completed is True
    output = truth.write(tmp_path / "ground_truth.json")
    payload = __import__("json").loads(output.read_text(encoding="utf-8"))
    assert payload["schema"] == SURFACE_SCHEMA
    assert payload["window_title"] == SURFACE_TITLE
    assert payload["pixel_only_external_target"] is True
    assert payload["hidden_control_api"] is False
    assert payload["hit_count"] == 2
    assert payload["miss_count"] == 1
    assert payload["completed"] is True
    assert payload["target_rgb"] == list(DEFAULT_TARGET_RGB)
    assert payload["completion_rgb"] == list(DEFAULT_COMPLETION_RGB)


def test_saved_product_candidate_is_normal_hierarchical_blueprint_and_standard_compile() -> None:
    registry = default_registry()
    parent = load_blueprint_v2(PARENT_PATH)
    child = load_blueprint_v2(CHILD_PATH)

    parent_report = validate_blueprint_v2(parent, registry, source_path=PARENT_PATH)
    child_report = validate_blueprint_v2(
        child,
        registry,
        source_path=CHILD_PATH,
        require_entry_node=False,
    )
    assert parent_report.ok, parent_report.errors
    assert child_report.ok, child_report.errors

    assert parent.entry_node == "start"
    assert len(parent.nodes) == 1
    assert len(parent.subblueprint_instances) == 1
    assert parent.resources == []
    assert parent.meta["normal_saved_blueprint"] is True
    assert parent.meta["no_purpose_specific_runtime"] is True

    assert len(child.nodes) == 16
    assert len(child.edges) == 21
    assert len(child.resources) == 9
    assert child.meta["no_purpose_specific_runtime"] is True
    assert child.meta["preserved_internal_node_ids"] is True
    assert child.blueprint_interface is not None

    input_binding = next(
        binding
        for binding in child.blueprint_interface.bindings
        if binding.internal_node_id == "gate_copy" and binding.internal_port_id == "exec_in"
    )
    assert input_binding.interface_port_id.startswith("in_exec_gate_copy_exec_in")
    assert any(
        edge.kind == "exec"
        and edge.src_node == "wait_copy"
        and edge.src_port == "success"
        and edge.dst_node == "gate_copy"
        and edge.dst_port == "exec_in"
        for edge in child.edges
    )

    window = next(resource for resource in child.resources if resource.resource_type == "window_binding")
    observer = next(resource for resource in child.resources if resource.resource_type == "observer_profile")
    policy = next(
        resource
        for resource in child.resources
        if resource.resource_type == "supervised_desktop_io_policy"
    )
    assert window.value["title_match"] == {"mode": "exact", "value": SURFACE_TITLE}
    assert window.value["process_executable"] == "python.exe"
    assert observer.value["observers"][0]["params"]["target_rgb"] == list(DEFAULT_TARGET_RGB)
    assert observer.value["observers"][0]["params"]["min_pixels"] == 8000
    assert policy.value["max_actions"] == DEFAULT_REQUIRED_HITS
    assert policy.value["allowed_actions"] == ["mouse_click"]

    plan = compile_blueprint_v2_to_runtime_plan(parent, registry, source_path=PARENT_PATH)
    assert plan.meta["canonical_hierarchical_composition"] is True
    assert plan.meta["canonical_hierarchical_unique_runner"] is True
    assert plan.meta["canonical_hierarchical_instance_count"] == 1
    assert all(node.op != "visual_target_click" for node in plan.nodes)
    assert any(node.id.endswith("/scene_copy") and node.op == "scene_state_source" for node in plan.nodes)
    assert any(node.id.endswith("/click_copy") and node.op == "mouse_click" for node in plan.nodes)
    gate = next(node for node in plan.nodes if node.id.endswith("/gate_copy"))
    assert gate.params["max_dispatches"] == DEFAULT_REQUIRED_HITS
    assert gate.params["complete_on_dispatch_budget"] is True

    resolved = resolve_saved_blueprint_execution_bounds(
        CanonicalApplicationRunRequest(PARENT_PATH)
    )
    assert resolved.max_steps is not None
    assert resolved.max_steps > 100
    assert resolved.max_steps >= int(child.settings["max_steps"])




def test_visual_target_click_gate_closes_after_declared_two_dispatches() -> None:
    child = load_blueprint_v2(CHILD_PATH)
    gate = next(node for node in child.nodes if node.id == "gate_copy")
    state = advance_bounded_cycle_gate(
        gate_id=gate.id,
        max_cycles=int(gate.params["max_cycles"]),
        max_elapsed_ms=int(gate.params["max_elapsed_ms"]),
        dispatch_count=DEFAULT_REQUIRED_HITS,
        max_dispatches=int(gate.params["max_dispatches"]),
        complete_on_dispatch_budget=bool(gate.params["complete_on_dispatch_budget"]),
        now_monotonic=100.0,
    )
    assert state.outcome == "completed"
    assert state.detail == "bounded_dispatch_budget_completed"
    assert state.remaining_dispatches == 0


def test_live_auto_resolves_policy_from_effective_hierarchical_saved_graph() -> None:
    request = CanonicalApplicationRunRequest(
        PARENT_PATH,
        execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=True,
        source_surface="visual_target_click_hierarchical_live_gate",
    )
    resolved = resolve_saved_blueprint_live_execution_request(request)
    assert resolved.execution_mode == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
    assert resolved.emergency_stop_armed is True
    assert resolved.human_takeover_priority is True

    service = CanonicalApplicationRunService()
    ticket = service.reserve(request)
    try:
        assert ticket.request.execution_mode == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
        assert ticket.request.max_steps is not None
        assert ticket.request.max_steps > 100
    finally:
        service._active.pop(ticket.run_id, None)


def test_hierarchical_supervised_live_authorization_uses_effective_saved_graph() -> None:
    request = resolve_saved_blueprint_live_execution_request(
        CanonicalApplicationRunRequest(
            PARENT_PATH,
            execution_mode=APPLICATION_MODE_LIVE_AUTO,
            operator_confirmed_real_input=True,
            source_surface="visual_target_click_hierarchical_authorization_gate",
        )
    )
    service = CanonicalApplicationRunService()
    services = service._apply_run_scoped_supervised_authorization(
        request,
        compiled=compile_saved_blueprint_product(PARENT_PATH),
        run_id="run_hierarchical_authorization_gate",
        services=RuntimeServiceBundle(),
    )
    authorization = services.supervised_desktop_authorization
    assert authorization is not None
    assert authorization.policy_id == "supervised_policy:visual_target_click_source"
    assert authorization.run_id == "run_hierarchical_authorization_gate"
    assert authorization.operator_confirmed is True
    assert authorization.emergency_stop_armed is True
    assert authorization.human_takeover_priority is True
    assert authorization.allowed_actions == ("mouse_click",)
    assert authorization.max_actions == DEFAULT_REQUIRED_HITS


def test_hierarchical_live_auto_still_fails_closed_for_two_effective_policies(
    tmp_path: Path,
) -> None:
    payload = json.loads(PARENT_PATH.read_text(encoding="utf-8"))
    payload["subblueprints"][0]["path"] = CHILD_PATH.resolve().as_posix()
    child_payload = json.loads(CHILD_PATH.read_text(encoding="utf-8"))
    second_policy = copy.deepcopy(
        next(
            item
            for item in child_payload["resources"]
            if item.get("resource_type") == "supervised_desktop_io_policy"
        )
    )
    second_policy["id"] = "second_supervised_policy"
    second_policy["name"] = "Second Supervised Policy"
    second_policy["value"]["policy_id"] = "supervised_policy:second_authority"
    payload["resources"].append(second_policy)
    path = tmp_path / "ambiguous_hierarchical_policy.blueprint_v2.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    request = CanonicalApplicationRunRequest(
        path,
        execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=True,
    )
    with pytest.raises(ValueError, match="LIVE_EXECUTION_POLICY_AMBIGUOUS"):
        resolve_saved_blueprint_live_execution_request(request)

def test_candidate_has_no_page_benchmark_or_coordinate_specialization() -> None:
    parent_text = PARENT_PATH.read_text(encoding="utf-8").lower()
    child_text = CHILD_PATH.read_text(encoding="utf-8").lower()
    combined = parent_text + child_text
    assert "human_benchmark" not in combined
    assert "aim_trainer" not in combined
    assert "hardcoded_action_coordinates" not in combined
    child = json.loads(CHILD_PATH.read_text(encoding="utf-8"))
    capture_source = next(
        item for item in child["resources"]
        if item.get("resource_type") == "capture_source"
    )
    assert capture_source["value"]["roi"] == {
        "unit": "normalized",
        "x": 0,
        "y": 0,
        "width": 1,
        "height": 1,
    }
    assert '"target_mode": "connected_action_target"' in child_text



def test_product_gate_bat_pins_exact_saved_root_and_waits_for_window_binding() -> None:
    bat_path = Path(__file__).resolve().parents[1] / "scripts" / "run_visual_target_click_product_closure_candidate_keep_open.bat"
    text = bat_path.read_text(encoding="utf-8").lower()
    assert "set \"candidate_root=examples\\visual_target_click_product_closure_v4332_hotfix9\\root.blueprint_v2.json\"" in text
    assert "-m automation_studio.ui_qt.app --project \"%candidate_root%\"" in text
    assert "resolve_window_target(windowservice()" in text
    assert "wait_for_toy_window(title, 15.0)" in text
    assert "no stale target surface is open" in text
    assert "open this normal saved blueprint" not in text


def test_generic_bounded_gate_counts_completed_atomic_input_action_receipts() -> None:
    from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeNode, RuntimePlan
    from automation_studio.runtime_plan.runner import RuntimeInputResult, run_minimal_runtime_plan

    plan = RuntimePlan(
        project_name="Atomic Input Dispatch Budget Closure",
        entry_node="gate",
        settings={"real_input": True},
        nodes=[
            RuntimeNode(
                id="gate",
                op="bounded_cycle_gate",
                params={
                    "max_cycles": 10,
                    "max_elapsed_ms": 10000,
                    "max_dispatches": 2,
                    "complete_on_dispatch_budget": True,
                },
            ),
            RuntimeNode(
                id="click",
                op="mouse_click",
                params={
                    "x": 10,
                    "y": 20,
                    "button": "left",
                    "target_mode": "explicit",
                    "coordinate_space": "screen",
                },
            ),
            RuntimeNode(id="wait", op="wait", params={"seconds": 0.0}),
            RuntimeNode(id="done", op="log", params={"message": "done"}),
        ],
        edges=[
            RuntimeEdge("gate_continue", "exec", "gate", "continue", "click", "exec_in"),
            RuntimeEdge("gate_completed", "exec", "gate", "completed", "done", "exec_in"),
            RuntimeEdge("click_success", "exec", "click", "success", "wait", "exec_in"),
            RuntimeEdge("wait_success", "exec", "wait", "success", "gate", "exec_in"),
        ],
    )
    issued: list[str] = []

    def input_executor(node: RuntimeNode, _plan: RuntimePlan, *_args: object) -> RuntimeInputResult:
        dispatch_id = f"input:test:{len(issued) + 1}"
        issued.append(dispatch_id)
        return RuntimeInputResult(
            ok=True,
            detail="atomic input completed",
            input_result={
                "ok": True,
                "action": node.op,
                "dry_run": False,
                "metadata": {
                    "dispatch_id": dispatch_id,
                    "input_dispatch_id": dispatch_id,
                    "dispatch_phase": "COMPLETED",
                    "output_dispatch_lifecycle": {
                        "dispatch_id": dispatch_id,
                        "phase": "COMPLETED",
                        "terminal": True,
                    },
                },
            },
        )

    result = run_minimal_runtime_plan(
        plan,
        max_steps=20,
        skip_wait=True,
        input_executor=input_executor,
    )

    assert result.ok, result.error
    assert issued == ["input:test:1", "input:test:2"]
    assert result.visited[-1] == "done"
    gate_outcomes = [event.outcome for event in result.trace if event.node_id == "gate"]
    assert gate_outcomes == ["continue", "continue", "completed"]
    assert any(
        event.node_id == "gate" and event.detail == "bounded_dispatch_budget_completed"
        for event in result.trace
    )


def test_compiled_visual_target_click_candidate_auto_terminals_after_two_atomic_receipts() -> None:
    from automation_studio.runtime_plan.runner import RuntimeInputResult, run_minimal_runtime_plan
    from automation_studio.scene_state_source import RuntimeSceneStateSourceResult

    plan = compile_blueprint_v2_to_runtime_plan(
        load_blueprint_v2(PARENT_PATH),
        default_registry(),
        source_path=PARENT_PATH,
    )
    counts = {"scene": 0, "input": 0}

    def scene_state_provider(**_kwargs: object) -> RuntimeSceneStateSourceResult:
        counts["scene"] += 1
        index = counts["scene"]
        return RuntimeSceneStateSourceResult(
            ok=True,
            scene_state={
                "schema_version": "scene_state_v0_1",
                "fresh": True,
                "frame_id": str(index),
                "observed_at_ms": 1000 + index,
                "expires_at_ms": 2000 + index,
                "coordinate_space": "window_client",
                "evidence_ids": [f"evidence:{index}"],
                "entities": [],
                "player": {"position": None, "evidence_ids": []},
                "navigation": {
                    "target_visible": True,
                    "target_position": {"x": 100 + index, "y": 200 + index},
                    "target_id": f"target:{index}",
                    "evidence_ids": [f"evidence:{index}"],
                },
                "facts": {},
                "measurements": {},
                "observations": {},
                "ui": {"menu_open": False},
            },
        )

    def input_executor(node: object, _plan: object, *_args: object) -> RuntimeInputResult:
        counts["input"] += 1
        dispatch_id = f"input:compiled-candidate:{counts['input']}"
        return RuntimeInputResult(
            ok=True,
            detail="compiled candidate atomic input completed",
            input_result={
                "ok": True,
                "action": getattr(node, "op", "mouse_click"),
                "dry_run": False,
                "metadata": {
                    "dispatch_id": dispatch_id,
                    "input_dispatch_id": dispatch_id,
                    "dispatch_phase": "COMPLETED",
                    "output_dispatch_lifecycle": {
                        "dispatch_id": dispatch_id,
                        "phase": "COMPLETED",
                        "terminal": True,
                    },
                },
            },
        )

    result = run_minimal_runtime_plan(
        plan,
        max_steps=100,
        skip_wait=True,
        scene_state_provider=scene_state_provider,
        input_executor=input_executor,
    )

    assert result.ok, result.error
    assert counts == {"scene": 2, "input": 2}
    assert result.visited[-1].endswith("/done_copy")
    gate_events = [event for event in result.trace if event.node_id.endswith("/gate_copy")]
    assert [event.outcome for event in gate_events] == ["continue", "continue", "completed"]
    assert gate_events[-1].detail == "bounded_dispatch_budget_completed"
