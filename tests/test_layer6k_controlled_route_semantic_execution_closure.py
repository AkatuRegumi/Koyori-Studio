from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from automation_studio.architecture_guard import guard_node_specs
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import (
    _DeterministicApplicationService,
    _request,
)
from automation_studio.controller_product import ContinuousMoveToControllerExecutor
from automation_studio.decision_profile_stack import (
    build_decision_profile_stack_revalidation_context,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.port_compatibility import port_allows_new_authoring_edge

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6k_controlled_route_semantic_execution_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6k_controlled_route_semantic_execution.blueprint_v2.json"


def _scene(*, captured: float, frame_id: str, player_x: float, danger: bool = False, coordinate_space: str = "window_client") -> dict:
    now_ms = int(round(captured * 1000.0))
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": frame_id,
        "coordinate_space": coordinate_space,
        "observed_at_ms": now_ms,
        "expires_at_ms": now_ms + 2000,
        "facts": {"danger": bool(danger)},
        "route_progress": {
            "route_id": "route_main",
            "completed_waypoint_ids": [],
            "blocked_waypoint_ids": [],
            "recovery_requested": False,
        },
        "player": {"position": {"x": float(player_x), "y": 175.5}},
        "entities": [],
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "materialization:layer6k",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": coordinate_space,
                "captured_at_monotonic": float(captured),
            }
        },
    }


def _action_target_from_compiled_stack(plan, *, captured: float) -> dict:
    scene = _scene(captured=captured, frame_id="frame:initial", player_x=100.0)
    now_ms = int(round(captured * 1000.0))
    stack_node = plan.node_map()["decision_stack"]
    stack_payload = dict(stack_node.params["decision_profile_stack_payload"])
    evaluation = evaluate_contextual_decision_profile_stack(
        scene,
        stack_payload,
        now_ms=now_ms,
        require_strategy_projection=False,
    )
    arbitration = arbitrate_intent_candidates(
        evaluation["candidates"],
        now_ms=now_ms,
        scene_fresh=True,
        current_scene_state=scene,
    )
    assert arbitration.active_intent is not None
    context = build_decision_profile_stack_revalidation_context(
        stack_payload,
        stack_id=str(stack_node.params.get("decision_profile_stack_id", "") or ""),
        source_node_id="decision_stack",
    )
    admission = admit_intent_dispatch(
        arbitration.active_intent.to_dict(),
        scene,
        now_ms=now_ms,
        expected_arbitration_revision=arbitration.arbitration_revision,
        decision_profile_revalidation_context=context,
        require_latest_priority_revalidation=True,
        max_target_revalidation_delta_px=2.0,
    )
    assert admission.admitted is True
    return dict(admission.action_target or {})


class _NoopPulseDriver:
    def __init__(self) -> None:
        self.input_clean = True
        self.receipts: list[dict] = []
        self.release_reasons: list[str] = []

    def release_all(self, reason: str) -> bool:
        self.release_reasons.append(str(reason))
        return True


def test_layer6k_nodespec_accepts_exact_action_target_and_architecture_guard_closes() -> None:
    registry = default_registry()
    continuous = registry.get("controller.continuous_move_to_task")
    admission = registry.get("orchestrator.intent_dispatch_admission")
    action_input = next(item for item in continuous.inputs if item.name == "action_target")
    action_output = next(item for item in admission.outputs if item.name == "action_target")
    target_mode = next(item for item in continuous.params if item.name == "target_mode")

    assert action_input.port_type == action_output.port_type == "action_target"
    assert port_allows_new_authoring_edge(action_output) is True
    assert target_mode.default == "scene_path"
    assert {"scene_path", "action_target"} <= set(target_mode.choices)
    assert set(target_mode.choices) == {"scene_path", "action_target", "spatial_action_target"}
    assert "action_target_exact_preissue_revalidation" in continuous.capabilities
    report = guard_node_specs(registry)
    assert not [item for item in report.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]


def test_layer6k_saved_blueprint_compiles_admission_to_existing_controller_without_second_runner() -> None:
    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    continuous = plan.node_map()["continuous"]
    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert continuous.op == "controller_task"
    assert continuous.params["target_mode"] == "action_target"
    binding = continuous.input_bindings["action_target"]
    assert binding.source_node == "admission"
    assert binding.source_port == "action_target"
    assert binding.source_type == "action_target"
    assert plan.meta.get("runtime_plan_handbuilt") is False


def test_layer6k_canonical_product_executes_route_spatial_target_through_existing_controller_and_inputownership() -> None:
    service = _DeterministicApplicationService()
    outcome = service.run(_request(PROJECT, run_id="layer6k-canonical-success"))
    result = outcome.result
    assert outcome.receipt.ok is True
    assert result is not None
    assert result.visited == [
        "start",
        "scene_source",
        "decision_stack",
        "arbiter",
        "admission",
        "continuous",
        "done",
    ], {
        "continuous_reason": (
            result.data_outputs.get("continuous", {})
            .get("controller_result", {}).get("reason")
        ),
        "continuous_receipts": (
            result.data_outputs.get("continuous", {})
            .get("controller_result", {}).get("receipts", [])[-2:]
        ),
        "receipt_error": outcome.receipt.error,
    }
    action_target = result.data_outputs["admission"]["action_target"]
    controller = result.data_outputs["continuous"]["controller_result"]
    assert action_target["metadata"]["target_reference_kind"] == "spatial"
    assert action_target["metadata"]["target_waypoint_id"] == "wp_target"
    assert controller["ok"] is True
    assert controller["outcome"] == "success"
    assert controller["target_mode"] == "action_target"
    assert controller["action_target_coordinate_space"] == "window_client"
    assert controller["final_admission_check_count"] == controller["atomic_action_count"]
    assert controller["final_admission_check_count"] >= 3
    assert controller["last_final_admission"]["admitted"] is True
    assert controller["input_clean"] is True
    assert controller["real_input"] is True
    assert service.world.requests
    assert [item.action for item in service.world.requests] == [
        value
        for _ in range(controller["atomic_action_count"])
        for value in ("key_down", "key_up")
    ]
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False


def test_layer6k_controller_rechecks_decision_stack_before_each_pulse_and_cancels_on_new_higher_priority_behavior() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    base_node = plan.node_map()["continuous"]
    t0 = time.monotonic()
    action_target = _action_target_from_compiled_stack(plan, captured=t0)
    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={**dict(base_node.params), "__bound_action_target": action_target},
    )
    scenes = [
        _scene(captured=t0 + 0.010, frame_id="frame:1", player_x=100.0, danger=False),
    ]
    after_first = _scene(captured=t0 + 0.020, frame_id="frame:2", player_x=150.0, danger=True)
    atomic_calls: list[dict] = []

    def scene_provider(**_kwargs):
        return scenes.pop(0)

    def atomic_executor(*, envelope, **_kwargs):
        atomic_calls.append(dict(envelope))
        return {
            "receipt_id": f"receipt:{len(atomic_calls)}",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic first route pulse",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": _scene(captured=t0 + 0.010, frame_id="frame:1", player_x=100.0),
                    "after_scene": after_first,
                },
            },
        }

    driver = _NoopPulseDriver()
    executor = ContinuousMoveToControllerExecutor(
        profile=SimpleNamespace(max_duration_ms=15000),
        atomic_executor=atomic_executor,
        scene_state_provider=scene_provider,
        input_driver=driver,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    payload = result.controller_result
    assert result.outcome == "cancelled"
    assert len(atomic_calls) == 1
    assert payload["atomic_action_count"] == 1
    assert payload["final_admission_check_count"] == 2
    assert payload["cancelled_before_issue"] is True
    assert payload["last_final_admission"]["reason"] == "higher_priority_candidate_available_at_issue"
    assert payload["reason"].endswith("higher_priority_candidate_available_at_issue")
    assert driver.input_clean is True


def test_layer6k_action_target_coordinate_space_mismatch_fails_before_any_semantic_pulse() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    base_node = plan.node_map()["continuous"]
    t0 = time.monotonic()
    action_target = _action_target_from_compiled_stack(plan, captured=t0)
    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={**dict(base_node.params), "__bound_action_target": action_target},
    )
    atomic_calls: list[dict] = []
    driver = _NoopPulseDriver()
    executor = ContinuousMoveToControllerExecutor(
        profile=SimpleNamespace(max_duration_ms=15000),
        atomic_executor=lambda **kwargs: atomic_calls.append(kwargs),
        scene_state_provider=lambda **_kwargs: _scene(
            captured=t0 + 0.010,
            frame_id="frame:desktop",
            player_x=100.0,
            coordinate_space="screen",
        ),
        input_driver=driver,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    assert result.ok is False
    assert result.controller_result["reason"] == "CONTINUOUS_MOVE_TO_ACTION_TARGET_COORDINATE_SPACE_MISMATCH"
    assert result.controller_result["atomic_action_count"] == 0
    assert result.controller_result["final_admission_check_count"] == 0
    assert atomic_calls == []
    assert driver.input_clean is True


def test_layer6k_continuous_controller_treats_capture_idle_as_no_new_evidence_not_player_loss() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    base_node = plan.node_map()["continuous"]
    t0 = time.monotonic()
    action_target = _action_target_from_compiled_stack(plan, captured=t0)
    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={
            **dict(base_node.params),
            "__bound_action_target": action_target,
            "arrival_confirmation_frames": 1,
        },
    )
    idle = _scene(captured=t0 + 0.010, frame_id="", player_x=100.0)
    idle["player"] = {"position": None}
    idle["perception"] = {
        "capture_idle": True,
        "capture_idle_reason": "capture_provider_no_new_frame",
        "frame_manifest": {},
    }
    observed = _scene(captured=t0 + 0.020, frame_id="frame:1", player_x=100.0)
    scenes = [idle, observed]
    atomic_calls: list[dict] = []

    target_x = float(action_target["x"])
    after = _scene(captured=t0 + 0.030, frame_id="frame:2", player_x=target_x)

    def scene_provider(**_kwargs):
        return scenes.pop(0)

    def atomic_executor(*, envelope, **_kwargs):
        atomic_calls.append(dict(envelope))
        return {
            "receipt_id": "receipt:idle-recovery",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic route pulse after transient idle",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": observed,
                    "after_scene": after,
                },
            },
        }

    driver = _NoopPulseDriver()
    executor = ContinuousMoveToControllerExecutor(
        profile=SimpleNamespace(max_duration_ms=15000),
        atomic_executor=atomic_executor,
        scene_state_provider=scene_provider,
        input_driver=driver,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    payload = result.controller_result

    assert result.ok is True
    assert result.outcome == "success"
    assert payload["transient_capture_idle_observation_count"] == 1
    assert payload["atomic_action_count"] == 1
    assert len(atomic_calls) == 1
    assert "continuous_move_to_capture_idle" in driver.release_reasons
    assert payload["reason"] == "continuous_move_to_arrived"
    assert driver.input_clean is True


def test_layer6k_hold_reads_committed_owner_scene_without_synchronous_capture() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    base_node = plan.node_map()["continuous"]
    t0 = time.monotonic()
    action_target = _action_target_from_compiled_stack(plan, captured=t0)
    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={**dict(base_node.params), "__bound_action_target": action_target},
    )
    initial = _scene(captured=t0 + 0.010, frame_id="frame:1", player_x=100.0)
    idle = _scene(captured=t0 + 0.020, frame_id="", player_x=100.0)
    idle["player"] = {"position": None}
    idle["perception"] = {
        "capture_idle": True,
        "capture_idle_reason": "capture_provider_no_new_frame",
        "frame_manifest": {},
    }
    scenes = [initial, idle]
    danger_after = _scene(captured=t0 + 0.030, frame_id="frame:2", player_x=150.0, danger=True)

    class _GuardDriver(_NoopPulseDriver):
        def __init__(self) -> None:
            super().__init__()
            self.guard = None

        def bind_hold_guard(self, guard, *, interval_ms: int = 0) -> None:
            self.guard = guard

    driver = _GuardDriver()
    # Capture idle is not a new published fact. The official latest-state
    # interface retains the current committed observation; holding must not
    # invoke the provider (which could block in Capture/model inference).
    driver.supervised_runtime = SimpleNamespace(latest_scene_state_peek=lambda: initial)
    guard_results: list[bool] = []

    def scene_provider(**_kwargs):
        return scenes.pop(0)

    def atomic_executor(*, envelope, **_kwargs):
        assert callable(driver.guard)
        guard_results.append(bool(driver.guard()))
        return {
            "receipt_id": "receipt:hold-idle",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic pulse survives idle hold probe",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": initial,
                    "after_scene": danger_after,
                },
            },
        }

    executor = ContinuousMoveToControllerExecutor(
        profile=SimpleNamespace(max_duration_ms=15000),
        atomic_executor=atomic_executor,
        scene_state_provider=scene_provider,
        input_driver=driver,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    payload = result.controller_result

    assert guard_results == [True]
    assert scenes == [idle]
    assert payload["hold_preemption_capture_idle_count"] == 0
    assert payload["hold_preemption_rejection_count"] == 0
    assert payload["atomic_action_count"] == 1
    assert result.outcome == "cancelled"
    assert payload["last_final_admission"]["reason"] == "higher_priority_candidate_available_at_issue"
    assert driver.input_clean is True
