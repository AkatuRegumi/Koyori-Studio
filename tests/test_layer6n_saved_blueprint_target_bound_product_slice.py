from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import time

import pytest

from automation_studio.behavior_profile import BehaviorProfile
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.services.input_service import InputResult, InputService

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6n_saved_blueprint_target_bound_product_slice",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6n_target_bound_semantic_action_product.blueprint_v2.json"


def _behavior_payload() -> dict:
    project = load_blueprint_v2(PROJECT)
    resource = next(item for item in project.resources if item.id == "behavior_layer6n_target_bound")
    return deepcopy(dict(resource.value))


class _TwoTargetWorld:
    def __init__(self, *, affected_target: str) -> None:
        self.affected_target = str(affected_target)
        self.frame_id = 0
        self.hp = {"a": 100, "b": 100}
        self.input_requests: list[object] = []

    def scene(self) -> dict:
        self.frame_id += 1
        captured = time.monotonic()
        now_ms = int(round(captured * 1000.0))
        entities = []
        for key, priority, x in (("a", 100, 100.0), ("b", 50, 240.0)):
            entities.append(
                {
                    "entity_id": f"enemy:{key}",
                    "track_id": f"track:{key}",
                    "stable_identity": f"track:{key}",
                    "role": "enemy",
                    "visible": True,
                    "confidence": 0.95,
                    "last_seen_ms": now_ms,
                    "evidence_ids": [f"evidence:{key}:{self.frame_id}"],
                    "position": {"x": x, "y": 50.0},
                    "intent_priority": priority,
                    "hp": int(self.hp[key]),
                }
            )
        return {
            "schema_version": "scene_state_v0_1",
            "fresh": True,
            "frame_id": f"frame:{self.frame_id}",
            "coordinate_space": "window_client",
            "observed_at_ms": now_ms,
            "expires_at_ms": now_ms + 2000,
            "entities": entities,
            "evidence_ids": [f"evidence:frame:{self.frame_id}"],
            "perception": {
                "frame_manifest": {
                    "frame_id": f"frame:{self.frame_id}",
                    "materialization_id": "materialization:layer6n-saved-blueprint",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                    "captured_at_monotonic": captured,
                }
            },
        }

    def provider(self, **_kwargs) -> dict:
        return {
            "ok": True,
            "scene_state": self.scene(),
            "detail": "layer6n_two_same_class_targets",
        }


class _DeterministicDryInputService:
    def __init__(self, world: _TwoTargetWorld) -> None:
        self.world = world

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request) -> InputResult:
        self.world.input_requests.append(request)
        metadata = dict(getattr(request, "metadata", {}) or {})
        if (
            str(getattr(request, "action", "") or "") in {"key_press", "key_down"}
            and str(metadata.get("semantic_action", "") or "") == "attack"
        ):
            self.world.hp[self.world.affected_target] -= 30
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            dry_run=True,
            requires_foreground=False,
            foreground_activated=False,
            safety_confirmed=True,
            real_input_enabled=False,
            metadata={"layer6n_saved_blueprint_fixture": True},
        )


def _run(*, affected_target: str):
    world = _TwoTargetWorld(affected_target=affected_target)
    product = run_saved_blueprint_product(
        PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=_DeterministicDryInputService(world),
            input_sleep_fn=lambda _seconds: None,
            input_now_ms=lambda: int(round(time.monotonic() * 1000.0)),
        ),
        max_steps=48,
        skip_wait=True,
    )
    return product, world


def test_layer6n_behavior_profile_authoring_requires_bound_target_verification_for_target_expansion() -> None:
    good = _behavior_payload()
    profile = BehaviorProfile.from_dict(good)
    rule = profile.candidate_rules[0]
    assert rule["for_each"]["path"] == "entities"
    assert rule["candidate"]["payload"]["semantic_action"] == "attack"
    assert rule["candidate"]["payload"]["verification"]["scope"] == "bound_target"

    wrong_scope = deepcopy(good)
    wrong_scope["candidate_rules"][0]["candidate"]["payload"]["verification"]["scope"] = "scene"
    with pytest.raises(ValueError, match="target-expanded semantic_action requires"):
        BehaviorProfile.from_dict(wrong_scope)

    missing_verification = deepcopy(good)
    missing_verification["candidate_rules"][0]["candidate"]["payload"].pop("verification")
    with pytest.raises(TypeError, match="semantic_action requires candidate.payload.verification"):
        BehaviorProfile.from_dict(missing_verification)


def test_layer6n_normal_saved_blueprint_compiles_target_bound_semantic_path_on_standard_compiler() -> None:
    project = load_blueprint_v2(PROJECT)
    validation = validate_blueprint_v2(project, default_registry())
    assert validation.ok is True, validation.errors

    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    nodes = plan.node_map()

    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert plan.meta["runtime_plan_handbuilt"] is False
    assert nodes["decision_stack"].op == "contextual_decision_profile_stack"
    assert nodes["admission"].op == "intent_dispatch_admission"
    assert nodes["attack"].op == "controller_task"
    assert nodes["attack"].params["semantic_action_mode"] == "admitted_request"
    assert nodes["attack"].input_bindings["semantic_action_request"].source_node == "admission"
    assert nodes["attack"].input_bindings["semantic_action_request"].source_port == "semantic_action_request"
    assert nodes["attack"].input_bindings["game_control_profile"].resource_id == "controls"

    stack = dict(nodes["decision_stack"].params["decision_profile_stack_payload"])
    behavior_binding = stack["compiled_profile_bindings"][0]
    rule = behavior_binding["profile_payload"]["candidate_rules"][0]
    assert rule["candidate"]["payload"]["semantic_action"] == "attack"
    assert rule["candidate"]["payload"]["verification"]["scope"] == "bound_target"


def test_layer6n_saved_blueprint_selects_target_a_and_verifies_target_a_end_to_end() -> None:
    product, world = _run(affected_target="a")
    result = product.result

    assert result.ok is True
    assert result.visited == [
        "start",
        "scene_source",
        "decision_stack",
        "arbiter",
        "admission",
        "attack",
        "done",
    ]
    assert world.hp == {"a": 70, "b": 100}

    arbitration = result.data_outputs["arbiter"]["arbitration_result"]
    request = result.data_outputs["admission"]["semantic_action_request"]
    controller = result.data_outputs["attack"]["controller_result"]
    generic_input = dict(product.service_diagnostics.get("generic_input_product", {}) or {})

    assert arbitration["active_intent"]["target_identity"] == "track:a"
    assert request["schema_version"] == "semantic_action_request_v0_2"
    assert request["target"]["target_identity"] == "track:a"
    assert request["target"]["entity_id"] == "enemy:a"
    assert request["target"]["track_id"] == "track:a"
    assert request["verification"]["scope"] == "bound_target"
    assert controller["ok"] is True
    assert controller["outcome"] == "success"
    assert controller["target_identity"] == "track:a"
    assert controller["final_admission_check_count"] == 1
    assert controller["last_final_admission"]["admitted"] is True
    assert controller["input_clean"] is True
    assert generic_input["mode"] == "dry_run"
    assert generic_input["unique_runner"] is True
    assert generic_input["second_runner"] is False
    assert generic_input["input_clean"] is True
    assert all(getattr(item, "backend", "") == "dry_run" for item in world.input_requests)


def test_layer6n_saved_blueprint_does_not_verify_bound_target_a_from_same_class_target_b_change() -> None:
    product, world = _run(affected_target="b")
    result = product.result

    assert result.ok is True
    assert result.visited[-2:] == ["attack", "failed"]
    assert world.hp == {"a": 100, "b": 70}

    request = result.data_outputs["admission"]["semantic_action_request"]
    controller = result.data_outputs["attack"]["controller_result"]
    attempt = controller["attempts"][0]
    semantic_result = attempt["receipt"]["payload"]["semantic_action_result"]

    assert request["target"]["target_identity"] == "track:a"
    assert controller["ok"] is False
    assert controller["outcome"] == "failure"
    assert controller["target_identity"] == "track:a"
    assert semantic_result["verification_ok"] is False
    assert semantic_result["before_value"] == 100
    assert semantic_result["after_value"] == 100
    assert semantic_result["diagnostics"]["bound_target_identity"] == "track:a"
    assert semantic_result["diagnostics"]["after_target_present"] is True
    assert semantic_result["detail"] == "SEMANTIC_ACTION_POST_OBSERVATION_NOT_VERIFIED"


def test_layer6n_saved_blueprint_product_slice_uses_saved_game_control_product_not_host_executor_override() -> None:
    product, _world = _run(affected_target="a")
    generic_input = dict(product.service_diagnostics.get("generic_input_product", {}) or {})
    controller_product = dict(product.service_diagnostics.get("controller_product", {}) or {})

    assert generic_input["resource_id"] == "controls"
    assert generic_input["profile_id"] == "controls:layer6n_target_bound"
    assert generic_input["binding_count"] == 1
    assert generic_input["real_input"] is False
    assert controller_product["unique_runner"] is True
    assert controller_product["second_runner"] is False
