from __future__ import annotations

import time
from automation_studio.runtime_plan.run_control import RunControl
from types import SimpleNamespace

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.controller_product import BoundedVerifiedActionControllerExecutor
from automation_studio.decision_profile_stack import (
    build_decision_profile_stack_revalidation_context,
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch
from automation_studio.output_dispatch_final_admission import evaluate_output_dispatch_final_admission
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.target_bound_semantics import SEMANTIC_ACTION_TARGET_BINDING_SCHEMA

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6n_target_bound_semantic_action_verification",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(
    *,
    captured: float,
    frame_id: str,
    entities: list[dict],
    source_generation: int = 1,
) -> dict:
    now_ms = int(round(captured * 1000.0))
    return {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": frame_id,
        "coordinate_space": "window_client",
        "observed_at_ms": now_ms,
        "expires_at_ms": now_ms + 2000,
        "facts": {},
        "entities": entities,
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "materialization_id": "materialization:layer6n",
                "source_generation": int(source_generation),
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
                "captured_at_monotonic": float(captured),
            }
        },
    }


def _enemy(identity: str, *, x: float, hp: int, visible: bool = True) -> dict:
    return {
        "entity_id": f"entity:{identity}",
        "track_id": f"track:{identity}",
        "role": "enemy",
        "visible": bool(visible),
        "position": {"x": float(x), "y": 200.0},
        "health": int(hp),
        "confidence": 0.99,
        "evidence_ids": [f"evidence:{identity}"],
    }


def _stack_payload() -> dict:
    return {
        "schema_version": "decision_profile_stack_v0_1",
        "stack_id": "decision_profile_stack:layer6n",
        "scope": {},
        "selection_mode": "most_specific_per_kind",
        "compiled_profile_bindings": [
            {
                "binding_id": "behavior:layer6n",
                "profile_kind": "behavior_profile",
                "profile_id": "behavior:layer6n",
                "profile_contract": "test_behavior_profile_contract",
                "profile_scope": {},
                "binding_scope": {},
                "effective_scope": {},
                "priority": 10,
                "profile_payload": {
                    "schema_version": "behavior_profile_v0_1",
                    "profile_id": "behavior:layer6n",
                    "scope": {},
                    "default_candidate_ttl_ms": 900,
                    "candidate_rules": [
                        {
                            "rule_id": "attack_each_enemy",
                            "for_each": {
                                "path": "entities",
                                "as": "entity",
                                "where": [
                                    {"path": "entity.role", "operator": "eq", "value": "enemy"},
                                    {"path": "entity.visible", "operator": "truthy"},
                                ],
                            },
                            "candidate": {
                                "intent_kind": "semantic.attack",
                                "semantic_kind": "combat",
                                "priority": 60,
                                "utility": 0,
                                "payload": {
                                    "semantic_action": "attack",
                                    "verification": {
                                        "scope": "bound_target",
                                        "path": "health",
                                        "operator": "lt_before",
                                        "required_fresh": True,
                                    },
                                },
                            },
                        }
                    ],
                },
            }
        ],
    }


def _admitted_request(scene: dict) -> dict:
    now_ms = int(scene["observed_at_ms"])
    stack = _stack_payload()
    evaluation = evaluate_contextual_decision_profile_stack(
        scene,
        stack,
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
        stack,
        stack_id="decision_profile_stack:layer6n",
        source_node_id="decision_stack",
    )
    admission = admit_intent_dispatch(
        arbitration.active_intent.to_dict(),
        scene,
        now_ms=now_ms,
        expected_arbitration_revision=arbitration.arbitration_revision,
        decision_profile_revalidation_context=context,
        require_latest_priority_revalidation=True,
        max_target_revalidation_delta_px=12.0,
    )
    assert admission.admitted is True
    assert admission.action_target is None
    assert admission.semantic_action_request is not None
    return dict(admission.semantic_action_request)


def test_layer6n_two_same_class_targets_keep_selected_identity_in_semantic_request() -> None:
    t0 = time.monotonic()
    scene = _scene(
        captured=t0,
        frame_id="frame:two-enemies",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=100)],
    )
    request = _admitted_request(scene)
    target = dict(request["target"])
    metadata = dict(request["metadata"])

    assert request["schema_version"] == "semantic_action_request_v0_2"
    assert request["semantic_action"] == "attack"
    assert request["verification"]["scope"] == "bound_target"
    assert target["schema_version"] == SEMANTIC_ACTION_TARGET_BINDING_SCHEMA
    assert target["target_identity"] == "track:a"
    assert metadata["target_identity"] == "track:a"
    assert metadata["target_reference_kind"] == "entity"
    assert metadata["target_stable_key"].endswith(":track:a")
    assert "x" not in request and "y" not in request


def test_layer6n_newer_scene_cannot_substitute_same_class_target_b_for_bound_target_a() -> None:
    t0 = time.monotonic()
    source = _scene(
        captured=t0,
        frame_id="frame:source",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=100)],
    )
    request = _admitted_request(source)
    newer = _scene(
        captured=t0 + 0.020,
        frame_id="frame:newer",
        entities=[_enemy("b", x=420, hp=20)],
    )

    final = evaluate_output_dispatch_final_admission(
        {"semantic_action_request": request},
        latest_scene_state=newer,
        issue_boundary_monotonic=t0 + 0.021,
    )

    assert final.admitted is False
    assert final.outcome == "cancelled_before_issue"
    assert final.reason == "target_invalidated_by_newer_scene_at_issue"
    assert final.target_identity == "track:a"


class _InputSink:
    real_input = True

    def __init__(self) -> None:
        self._receipts: list[dict] = []
        self._clean = True

    def pulse(self, action, duration_ms: int) -> bool:
        self._receipts.append({"action": str(action.value), "duration_ms": int(duration_ms)})
        return True

    def release_all(self, reason: str) -> bool:
        self._clean = True
        return True

    @property
    def input_clean(self) -> bool:
        return self._clean

    @property
    def receipts(self) -> list[dict]:
        return list(self._receipts)


class _Profile:
    profile_id = "game_control:layer6n"

    def resolve(self, _action):
        return {"kind": "key", "key": "j"}


def test_layer6n_atomic_semantic_verification_does_not_succeed_on_wrong_target_instance() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:before",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=100)],
    )
    request = _admitted_request(before)
    wrong_after = _scene(
        captured=t0 + 0.010,
        frame_id="frame:after-wrong",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=1)],
    )
    scenes = {"before_action": before, "after_action": wrong_after}
    executor = SemanticActionExecutor(
        profile=_Profile(),
        input_sink=_InputSink(),
        scene_state_provider=lambda *, phase, **_kwargs: {**scenes[phase], "perception": {**scenes[phase].get("perception", {}), "frame_manifest": {**scenes[phase].get("perception", {}).get("frame_manifest", {}), "captured_at_monotonic": (time.sleep(0.02) or time.monotonic()) if phase == "after_action" else t0}}},
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: int(round((t0 + 0.020) * 1000.0)),
    )
    receipt = executor(
        envelope={
            "dispatch_id": "dispatch:layer6n:wrong-target",
            "goal_id": "goal:layer6n",
            "intent_id": "intent:layer6n",
            "binding_id": "binding:layer6n",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "payload": {
                "semantic_action": "attack",
                "verification": dict(request["verification"]),
                "bound_target": dict(request["target"]),
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
                "press_ms": 1,
            },
        },
        node=SimpleNamespace(id="attack"),
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "TIMEOUT"
    assert result["verification_ok"] is False
    assert result["before_value"] == 100
    assert result["after_value"] == 100
    assert result["diagnostics"]["bound_target_identity"] == "track:a"


def test_layer6n_controller_rechecks_bound_target_effect_even_if_atomic_receipt_claims_success() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:controller-before",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=100)],
    )
    request = _admitted_request(before)
    wrong_after = _scene(
        captured=t0 + 0.010,
        frame_id="frame:controller-after",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=1)],
    )

    def atomic_executor(*, envelope, **_kwargs):
        return {
            "receipt_id": "receipt:layer6n",
            "dispatch_id": str(envelope["dispatch_id"]),
            "goal_id": str(envelope["goal_id"]),
            "intent_id": str(envelope["intent_id"]),
            "binding_id": str(envelope["binding_id"]),
            "executor_ref": str(envelope["executor_ref"]),
            "status": "SUCCEEDED",
            "detail": "synthetic-claimed-success",
            "real_input": True,
            "payload": {
                "input_clean": True,
                "semantic_action_result": {
                    "before_scene": before,
                    "after_scene": wrong_after,
                },
            },
        }

    executor = BoundedVerifiedActionControllerExecutor(
        profile=SimpleNamespace(
            profile_id="authorable_verified_action:layer6n",
            max_attempts=1,
            max_duration_ms=5000,
            required_newer_scene=True,
            verification={},
        ),
        atomic_executor=atomic_executor,
        scene_state_provider=lambda **_kwargs: before,
        latest_scene_state_peek=lambda: before,
    )
    node = SimpleNamespace(
        id="attack",
        spec="controller.bounded_verified_action_task",
        params={
            "controller_kind": "bounded_verified_action",
            "semantic_action_mode": "admitted_request",
            "__bound_semantic_action_request": request,
            "retry_policy": "single_attempt",
            "max_attempts": 1,
            "max_duration_ms": 5000,
            "required_newer_scene": True,
            "press_ms": 1,
            "post_action_verify_attempts": 1,
            "post_action_verify_interval_ms": 0,
        },
    )
    result = executor(
        node=node,
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
        event_callback=lambda _event: None,
    )
    payload = result.controller_result

    assert result.ok is False
    assert result.outcome == "failure"
    assert payload["target_identity"] == "track:a"
    assert payload["bound_target"]["target_identity"] == "track:a"
    assert payload["attempts"][0]["before_target_present"] is True
    assert payload["attempts"][0]["after_target_present"] is True
    assert payload["attempts"][0]["verified"] is False


def test_layer6n_atomic_semantic_verification_succeeds_only_when_bound_target_changes() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:positive-before",
        entities=[_enemy("a", x=140, hp=100), _enemy("b", x=420, hp=100)],
    )
    request = _admitted_request(before)
    correct_after = _scene(
        captured=t0 + 0.010,
        frame_id="frame:positive-after",
        entities=[_enemy("a", x=140, hp=70), _enemy("b", x=420, hp=100)],
    )
    scenes = {"before_action": before, "after_action": correct_after}
    executor = SemanticActionExecutor(
        profile=_Profile(),
        input_sink=_InputSink(),
        scene_state_provider=lambda *, phase, **_kwargs: {**scenes[phase], "perception": {**scenes[phase].get("perception", {}), "frame_manifest": {**scenes[phase].get("perception", {}).get("frame_manifest", {}), "captured_at_monotonic": (time.sleep(0.02) or time.monotonic()) if phase == "after_action" else t0}}},
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: int(round((t0 + 0.020) * 1000.0)),
    )
    receipt = executor(
        envelope={
            "dispatch_id": "dispatch:layer6n:positive",
            "goal_id": "goal:layer6n",
            "intent_id": "intent:layer6n",
            "binding_id": "binding:layer6n",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "payload": {
                "semantic_action": "attack",
                "verification": dict(request["verification"]),
                "bound_target": dict(request["target"]),
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
                "press_ms": 1,
            },
        },
        node=SimpleNamespace(id="attack"),
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "SUCCEEDED"
    assert result["verification_ok"] is True
    assert result["before_value"] == 100
    assert result["after_value"] == 70
    assert result["diagnostics"]["bound_target_identity"] == "track:a"
    assert result["diagnostics"]["after_target_lineage_compatible"] is True


def test_layer6n_post_action_generation_change_cannot_verify_bound_target() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:generation-before",
        entities=[_enemy("a", x=140, hp=100)],
        source_generation=1,
    )
    request = _admitted_request(before)
    changed_generation = _scene(
        captured=t0 + 0.010,
        frame_id="frame:generation-after",
        entities=[_enemy("a", x=140, hp=1)],
        source_generation=2,
    )
    scenes = {"before_action": before, "after_action": changed_generation}
    executor = SemanticActionExecutor(
        profile=_Profile(),
        input_sink=_InputSink(),
        scene_state_provider=lambda *, phase, **_kwargs: {**scenes[phase], "perception": {**scenes[phase].get("perception", {}), "frame_manifest": {**scenes[phase].get("perception", {}).get("frame_manifest", {}), "captured_at_monotonic": (time.sleep(0.02) or time.monotonic()) if phase == "after_action" else t0}}},
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: int(round((t0 + 0.020) * 1000.0)),
    )
    receipt = executor(
        envelope={
            "dispatch_id": "dispatch:layer6n:generation",
            "goal_id": "goal:layer6n",
            "intent_id": "intent:layer6n",
            "binding_id": "binding:layer6n",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "payload": {
                "semantic_action": "attack",
                "verification": dict(request["verification"]),
                "bound_target": dict(request["target"]),
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
                "press_ms": 1,
            },
        },
        node=SimpleNamespace(id="attack"),
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "TIMEOUT"
    assert result["verification_ok"] is False
    assert result["diagnostics"]["after_target_lineage_compatible"] is False
    assert result["after_value"] is None


def _enemy_instance(*, entity_id: str, track_id: str, x: float, hp: int, visible: bool = True) -> dict:
    return {
        "entity_id": str(entity_id),
        "track_id": str(track_id),
        "role": "enemy",
        "visible": bool(visible),
        "position": {"x": float(x), "y": 200.0},
        "health": int(hp),
        "confidence": 0.99,
        "evidence_ids": [f"evidence:{entity_id}:{track_id}"],
    }


def _selected_target_bound_intent(scene: dict):
    now_ms = int(scene["observed_at_ms"])
    stack = _stack_payload()
    evaluation = evaluate_contextual_decision_profile_stack(
        scene,
        stack,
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
        stack,
        stack_id="decision_profile_stack:layer6n",
        source_node_id="decision_stack",
    )
    return arbitration, context


def test_layer6n_admission_rejects_same_entity_id_recreated_with_new_track_instance() -> None:
    t0 = time.monotonic()
    source = _scene(
        captured=t0,
        frame_id="frame:admission-instance",
        entities=[
            _enemy_instance(
                entity_id="entity:slot",
                track_id="track:old",
                x=140,
                hp=100,
            )
        ],
    )
    arbitration, context = _selected_target_bound_intent(source)

    # Preserve the exact Scene identity while replacing the concrete tracked
    # instance.  Admission must not fall back to entity_id and bind the new track.
    replaced = _scene(
        captured=t0,
        frame_id="frame:admission-instance",
        entities=[
            _enemy_instance(
                entity_id="entity:slot",
                track_id="track:new",
                x=145,
                hp=100,
            )
        ],
    )
    admission = admit_intent_dispatch(
        arbitration.active_intent.to_dict(),
        replaced,
        now_ms=int(replaced["observed_at_ms"]),
        expected_arbitration_revision=arbitration.arbitration_revision,
        decision_profile_revalidation_context=context,
        require_latest_priority_revalidation=True,
        max_target_revalidation_delta_px=12.0,
    )

    assert admission.admitted is False
    assert admission.reason == "target_not_present"
    assert admission.target_identity == "track:old"


def test_layer6n_exact_issue_rejects_recycled_track_id_for_different_entity_instance() -> None:
    t0 = time.monotonic()
    source = _scene(
        captured=t0,
        frame_id="frame:recycled-track-source",
        entities=[
            _enemy_instance(
                entity_id="entity:a",
                track_id="track:slot",
                x=140,
                hp=100,
            )
        ],
    )
    request = _admitted_request(source)
    assert request["target"]["track_id"] == "track:slot"
    assert request["target"]["entity_id"] == "entity:a"

    replacement = _scene(
        captured=t0 + 0.010,
        frame_id="frame:recycled-track-replacement",
        entities=[
            _enemy_instance(
                entity_id="entity:b",
                track_id="track:slot",
                x=142,
                hp=10,
            )
        ],
    )
    final = evaluate_output_dispatch_final_admission(
        {"semantic_action_request": request},
        latest_scene_state=replacement,
        issue_boundary_monotonic=t0 + 0.011,
    )

    assert final.admitted is False
    assert final.outcome == "cancelled_before_issue"
    assert final.reason == "target_invalidated_by_newer_scene_at_issue"
    assert final.target_identity == "track:slot"


def test_layer6n_post_verification_rejects_recycled_track_id_even_when_effect_matches() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:verify-recycled-before",
        entities=[
            _enemy_instance(
                entity_id="entity:a",
                track_id="track:slot",
                x=140,
                hp=100,
            )
        ],
    )
    request = _admitted_request(before)
    replacement_after = _scene(
        captured=t0 + 0.010,
        frame_id="frame:verify-recycled-after",
        entities=[
            _enemy_instance(
                entity_id="entity:b",
                track_id="track:slot",
                x=141,
                hp=1,
            )
        ],
    )
    scenes = {"before_action": before, "after_action": replacement_after}
    executor = SemanticActionExecutor(
        profile=_Profile(),
        input_sink=_InputSink(),
        scene_state_provider=lambda *, phase, **_kwargs: {**scenes[phase], "perception": {**scenes[phase].get("perception", {}), "frame_manifest": {**scenes[phase].get("perception", {}).get("frame_manifest", {}), "captured_at_monotonic": (time.sleep(0.02) or time.monotonic()) if phase == "after_action" else t0}}},
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: int(round((t0 + 0.020) * 1000.0)),
    )
    receipt = executor(
        envelope={
            "dispatch_id": "dispatch:layer6n:recycled-track",
            "goal_id": "goal:layer6n",
            "intent_id": "intent:layer6n",
            "binding_id": "binding:layer6n",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "payload": {
                "semantic_action": "attack",
                "verification": dict(request["verification"]),
                "bound_target": dict(request["target"]),
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
                "press_ms": 1,
            },
        },
        node=SimpleNamespace(id="attack"),
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "TIMEOUT"
    assert result["verification_ok"] is False
    assert result["before_value"] == 100
    assert result["after_value"] is None
    assert result["diagnostics"]["after_target_present"] is False


def test_layer6n_same_target_instance_may_move_and_still_verify_its_own_effect() -> None:
    t0 = time.monotonic()
    before = _scene(
        captured=t0,
        frame_id="frame:moving-target-before",
        entities=[
            _enemy_instance(
                entity_id="entity:a",
                track_id="track:a",
                x=140,
                hp=100,
            )
        ],
    )
    request = _admitted_request(before)
    moved_after = _scene(
        captured=t0 + 0.010,
        frame_id="frame:moving-target-after",
        entities=[
            _enemy_instance(
                entity_id="entity:a",
                track_id="track:a",
                x=147,
                hp=70,
            )
        ],
    )
    scenes = {"before_action": before, "after_action": moved_after}
    executor = SemanticActionExecutor(
        profile=_Profile(),
        input_sink=_InputSink(),
        scene_state_provider=lambda *, phase, **_kwargs: {**scenes[phase], "perception": {**scenes[phase].get("perception", {}), "frame_manifest": {**scenes[phase].get("perception", {}).get("frame_manifest", {}), "captured_at_monotonic": (time.sleep(0.02) or time.monotonic()) if phase == "after_action" else t0}}},
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: int(round((t0 + 0.020) * 1000.0)),
    )
    receipt = executor(
        envelope={
            "dispatch_id": "dispatch:layer6n:moving-target",
            "goal_id": "goal:layer6n",
            "intent_id": "intent:layer6n",
            "binding_id": "binding:layer6n",
            "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor",
            "task_type": "action",
            "payload": {
                "semantic_action": "attack",
                "verification": dict(request["verification"]),
                "bound_target": dict(request["target"]),
                "max_verify_attempts": 1,
                "verify_interval_ms": 0,
                "press_ms": 1,
            },
        },
        node=SimpleNamespace(id="attack"),
        plan=SimpleNamespace(),
        run_control=RunControl(run_id="unit-semantic-action"),
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "SUCCEEDED"
    assert result["verification_ok"] is True
    assert result["before_value"] == 100
    assert result["after_value"] == 70
    assert result["diagnostics"]["after_target_present"] is True


def test_layer6n_target_bound_semantic_request_can_use_latest_scene_age_grace_without_recapture() -> None:
    t0 = time.monotonic()
    source = _scene(
        captured=t0,
        frame_id="frame:age-grace-source",
        entities=[_enemy("a", x=140, hp=100)],
    )
    request = _admitted_request(source)
    metadata = request["metadata"]
    policy = metadata["dispatch_final_admission"]
    policy["required"] = True
    policy["max_source_frame_age_ms"] = 5.0
    policy["max_revalidated_source_frame_age_ms"] = 50.0
    policy["max_scene_observation_age_ms"] = 50.0
    policy["max_target_revalidation_delta_px"] = 12.0
    metadata["max_dispatch_source_frame_age_ms"] = 5.0
    metadata["max_revalidated_source_frame_age_ms"] = 50.0
    metadata["max_scene_observation_age_ms"] = 50.0
    metadata["max_target_revalidation_delta_px"] = 12.0

    newer = _scene(
        captured=t0 + 0.010,
        frame_id="frame:age-grace-newer",
        entities=[_enemy("a", x=145, hp=100)],
    )
    final = evaluate_output_dispatch_final_admission(
        {"semantic_action_request": request},
        latest_scene_state=newer,
        issue_boundary_monotonic=t0 + 0.020,
    )

    assert final.admitted is True
    assert final.reason == "fresh_scene_revalidation_grace"
    assert final.source_age_revalidated is True
    assert final.latest_scene_checked is True
    assert final.latest_scene_is_newer is True
    audit = final.diagnostics["admitted_targets"][0]
    assert audit["target_position_delta_px"] == 5.0
    assert audit["blocking_wait_performed"] is False
