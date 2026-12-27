from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from automation_studio.architecture_guard import guard_node_specs
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import (
    _DeterministicApplicationService,
    _DeterministicInputService,
    _DeterministicMssProvider,
    _request,
)
from automation_studio.controller_product import BoundedVerifiedActionControllerExecutor
from automation_studio.decision_profile_stack import (
    build_decision_profile_stack_revalidation_context,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch
from automation_studio.intent_freshness_composition import validate_intent_freshness_composition
from automation_studio.nodes.builtin import default_registry
from automation_studio.nodes.port_compatibility import port_allows_new_authoring_edge
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.blueprint_v2.serializer import load_blueprint_v2

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6l_unified_behavior_semantic_execution_preemption_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6l_unified_behavior_semantic_execution_preemption.blueprint_v2.json"


def _scene(*, captured: float, frame_id: str, danger: bool) -> dict:
    now_ms = int(round(captured * 1000.0))
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": frame_id,
        "coordinate_space": "window_client",
        "observed_at_ms": now_ms,
        "expires_at_ms": now_ms + 2000,
        "facts": {"danger": bool(danger)},
        "route_progress": {
            "route_id": "route_main",
            "completed_waypoint_ids": [],
            "blocked_waypoint_ids": [],
            "recovery_requested": False,
        },
        "player": {"position": {"x": 100.0, "y": 175.5}},
        "entities": [],
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "materialization:layer6l",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
                "captured_at_monotonic": float(captured),
            }
        },
    }


def _semantic_request_from_compiled_stack(plan, *, captured: float) -> dict:
    scene = _scene(captured=captured, frame_id="frame:danger", danger=True)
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
    assert arbitration.active_intent.intent_kind == "semantic.evade"
    assert arbitration.active_intent.target_bound is False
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
    )
    assert admission.admitted is True
    assert admission.action_target is None
    assert admission.semantic_action_request is not None
    return dict(admission.semantic_action_request)


class _DangerMssProvider(_DeterministicMssProvider):
    def capture_frame(self, *, region, frame_id):
        left, top, width, height = tuple(int(value) for value in region)
        self.world.capture_count += 1
        pixels = bytearray(bytes((30, 24, 20, 255)) * (width * height))

        def draw_rect(x: int, bgra: tuple[int, int, int, int]) -> None:
            marker_top = max(0, int(height * 0.42))
            marker_bottom = min(height, marker_top + 64)
            for y in range(marker_top, marker_bottom):
                for px in range(max(0, int(x)), min(width, int(x) + 58)):
                    offset = (y * width + px) * 4
                    pixels[offset : offset + 4] = bytes(bgra)

        draw_rect(self.world.player_x, (255, 220, 0, 255))
        if self.world.target_visible:
            draw_rect(self.world.target_x, (0, 210, 255, 255))
        if bool(getattr(self.world, "danger", False)):
            # BGRA for RGB(255,40,40).
            draw_rect(470, (40, 40, 255, 255))

        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="BGRA",
            data=bytes(pixels),
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            source="p2_deterministic_mss",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(left, top, width, height),
            metadata={
                "deterministic_p2": True,
                "backend_generation": 1,
                "device_generation": 1,
            },
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")


class _DangerInputService(_DeterministicInputService):
    def execute(self, request):
        result = super().execute(request)
        action = str(getattr(request, "action", "") or "")
        key = str(getattr(request, "key", "") or "").lower()
        if (
            action == "key_down"
            and key in {"a", "d"}
            and not bool(getattr(self.world, "danger_triggered", False))
        ):
            # First route pulse causes a higher-priority safety condition.
            self.world.danger = True
            self.world.danger_triggered = True
        if action == "key_press" and key == "space":
            # The admitted semantic.evade action clears the condition.
            self.world.danger = False
        return result


class _Layer6LDeterministicService(_DeterministicApplicationService):
    def __init__(self) -> None:
        super().__init__()
        self.world.danger = False
        self.world.danger_triggered = False
        self.capture_provider = _DangerMssProvider(self.world)
        self.input_service = _DangerInputService(self.world)


def test_layer6l_nodespec_closes_exact_semantic_request_authoring_without_fake_action_target() -> None:
    registry = default_registry()
    admission = registry.get("orchestrator.intent_dispatch_admission")
    bounded = registry.get("controller.bounded_verified_action_task")
    request_output = next(item for item in admission.outputs if item.name == "semantic_action_request")
    request_input = next(item for item in bounded.inputs if item.name == "semantic_action_request")
    semantic_exec = next(item for item in admission.outputs if item.name == "semantic_admitted")
    mode = next(item for item in bounded.params if item.name == "semantic_action_mode")

    assert request_output.port_type == request_input.port_type == "semantic_action_request"
    assert port_allows_new_authoring_edge(request_output) is True
    assert semantic_exec.port_type == "exec"
    assert mode.default == "fixed"
    assert set(mode.choices) == {"fixed", "admitted_request"}
    assert "semantic_action_request_exact_preissue_revalidation" in bounded.capabilities
    report = guard_node_specs(registry)
    assert not [item for item in report.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]


def test_layer6l_saved_blueprint_compiles_one_decision_pool_to_route_and_targetless_semantic_controllers() -> None:
    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    admission = plan.node_map()["admission"]
    continuous = plan.node_map()["continuous"]
    evade = plan.node_map()["evade"]

    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert continuous.op == evade.op == "controller_task"
    assert continuous.params["target_mode"] == "action_target"
    assert evade.params["semantic_action_mode"] == "admitted_request"
    assert continuous.input_bindings["action_target"].source_node == admission.id
    assert continuous.input_bindings["action_target"].source_port == "action_target"
    assert evade.input_bindings["semantic_action_request"].source_node == admission.id
    assert evade.input_bindings["semantic_action_request"].source_port == "semantic_action_request"
    assert plan.meta.get("runtime_plan_handbuilt") is False

    project = load_blueprint_v2(PROJECT)
    assert validate_intent_freshness_composition(project, default_registry()) == ()


def test_layer6l_targetless_behavior_admission_materializes_semantic_request_not_fake_entity_or_point() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    request = _semantic_request_from_compiled_stack(plan, captured=time.monotonic())
    metadata = dict(request["metadata"])

    assert request["schema_version"] == "semantic_action_request_v0_1"
    assert request["semantic_action"] == "dodge"
    assert request["verification"]["path"] == "facts.danger"
    assert metadata["target_reference_kind"] == "semantic"
    assert metadata["target_identity"] == ""
    assert metadata["target_stable_key"] == "behavior:danger"
    assert metadata["dispatch_admission_contract"]
    assert metadata["dispatch_final_admission"]["priority_revalidation"]["configured"] is True
    assert "x" not in request and "y" not in request
    assert "entity_id" not in request and "track_id" not in request


def test_layer6l_bounded_controller_revalidates_admitted_semantic_request_at_exact_issue_boundary() -> None:
    plan = compile_saved_blueprint_product(PROJECT).plan
    base_node = plan.node_map()["evade"]
    t0 = time.monotonic()
    request = _semantic_request_from_compiled_stack(plan, captured=t0)
    node = SimpleNamespace(
        id=base_node.id,
        spec=base_node.spec,
        params={**dict(base_node.params), "__bound_semantic_action_request": request},
    )
    before = _scene(captured=t0 + 0.010, frame_id="frame:danger-newer", danger=True)
    after = _scene(captured=t0 + 0.020, frame_id="frame:danger-cleared", danger=False)
    atomic_calls: list[dict] = []

    def atomic_executor(*, envelope, **_kwargs):
        atomic_calls.append(dict(envelope))
        return {
            "receipt_id": "receipt:evade",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic admitted dodge",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": before,
                    "after_scene": after,
                },
            },
        }

    executor = BoundedVerifiedActionControllerExecutor(
        profile=SimpleNamespace(
            profile_id="authorable_verified_action:evade",
            max_attempts=1,
            max_duration_ms=5000,
            required_newer_scene=True,
            verification={},
        ),
        atomic_executor=atomic_executor,
        scene_state_provider=lambda **_kwargs: before,
    )
    result = executor(node=node, plan=plan, run_control=None, event_callback=lambda _event: None)
    payload = result.controller_result

    assert result.ok is True
    assert result.outcome == "success"
    assert len(atomic_calls) == 1
    assert atomic_calls[0]["payload"]["semantic_action"] == "dodge"
    assert payload["semantic_action_mode"] == "admitted_request"
    assert payload["semantic_action"] == "dodge"
    assert payload["final_admission_check_count"] == 1
    assert payload["last_final_admission"]["admitted"] is True
    assert payload["atomic_action_count"] == 1
    assert payload["input_clean"] is True


def test_layer6l_canonical_product_preempts_route_executes_targetless_behavior_then_resumes_route_on_same_runner() -> None:
    service = _Layer6LDeterministicService()
    outcome = service.run(_request(PROJECT, run_id="layer6l-canonical-preempt-resume"))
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
        "scene_source",
        "decision_stack",
        "arbiter",
        "admission",
        "evade",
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
    requests = [(item.action, item.key) for item in service.world.requests]
    assert requests[:3] == [("key_down", "d"), ("key_up", "d"), ("key_press", "space")]
    assert sum(1 for item in requests if item == ("key_press", "space")) == 1
    assert all(key in {"d", "space"} for _action, key in requests)
    assert service.world.danger_triggered is True
    assert service.world.danger is False

    evade = result.data_outputs["evade"]["controller_result"]
    continuous = result.data_outputs["continuous"]["controller_result"]
    assert evade["ok"] is True
    assert evade["semantic_action_mode"] == "admitted_request"
    assert evade["semantic_action"] == "dodge"
    assert evade["final_admission_check_count"] == 1
    assert evade["atomic_action_count"] == 1
    assert evade["input_clean"] is True
    assert continuous["ok"] is True
    assert continuous["outcome"] == "success"
    assert continuous["target_mode"] == "action_target"
    assert continuous["final_admission_check_count"] == continuous["atomic_action_count"]
    assert continuous["input_clean"] is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
