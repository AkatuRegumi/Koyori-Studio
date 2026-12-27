from __future__ import annotations

from pathlib import Path
import time

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.services.input_service import InputResult, InputService

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6n_saved_blueprint_dynamic_target_lifecycle",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6n_target_bound_semantic_action_product.blueprint_v2.json"


class _DynamicTargetWorld:
    def __init__(
        self,
        *,
        pre_issue: str = "stable",
        post_input: str = "damage_a",
    ) -> None:
        self.pre_issue = str(pre_issue)
        self.post_input = str(post_input)
        self.frame_id = 0
        self.input_requests: list[object] = []
        self.effect_applied = False
        self.hp = {"a": 100, "b": 100}
        self.a_position = 100.0
        self.a_present = True
        self.a_entity_id = "enemy:a"
        self.a_track_id = "track:a"
        self.danger_visible = False

    def _apply_pre_issue_mutation(self) -> None:
        if self.pre_issue == "move_a":
            self.a_position = 180.0
        elif self.pre_issue == "disappear_a":
            self.a_present = False
        elif self.pre_issue == "replace_a_recycle_track":
            self.a_entity_id = "enemy:replacement"
            self.a_track_id = "track:a"
            self.a_position = 180.0
        elif self.pre_issue == "danger_interrupt":
            self.danger_visible = True

    def _apply_post_input_mutation(self) -> None:
        if self.effect_applied:
            return
        self.effect_applied = True
        if self.post_input == "damage_a":
            self.hp["a"] -= 30
        elif self.post_input == "move_and_damage_a":
            self.a_position = 330.0
            self.hp["a"] -= 30
        elif self.post_input == "replace_a_recycle_track_damage_replacement":
            self.a_entity_id = "enemy:replacement"
            self.a_track_id = "track:a"
            self.a_position = 330.0
            self.hp["a"] -= 30
        elif self.post_input == "damage_b":
            self.hp["b"] -= 30

    def scene(self) -> dict:
        self.frame_id += 1
        captured = time.monotonic()
        now_ms = int(round(captured * 1000.0))
        entities: list[dict] = []
        if self.a_present:
            entities.append(
                {
                    "entity_id": self.a_entity_id,
                    "track_id": self.a_track_id,
                    "stable_identity": self.a_track_id,
                    "role": "enemy",
                    "visible": True,
                    "confidence": 0.95,
                    "last_seen_ms": now_ms,
                    "evidence_ids": [f"evidence:a:{self.frame_id}"],
                    "position": {"x": self.a_position, "y": 50.0},
                    "intent_priority": 100,
                    "hp": int(self.hp["a"]),
                }
            )
        entities.append(
            {
                "entity_id": "enemy:b",
                "track_id": "track:b",
                "stable_identity": "track:b",
                "role": "enemy",
                "visible": True,
                "confidence": 0.95,
                "last_seen_ms": now_ms,
                "evidence_ids": [f"evidence:b:{self.frame_id}"],
                "position": {"x": 240.0, "y": 50.0},
                "intent_priority": 50,
                "hp": int(self.hp["b"]),
            }
        )
        if self.danger_visible:
            entities.append(
                {
                    "entity_id": "danger:incoming",
                    "track_id": "danger:incoming",
                    "stable_identity": "danger:incoming",
                    "role": "danger",
                    "visible": True,
                    "confidence": 0.99,
                    "last_seen_ms": now_ms,
                    "evidence_ids": [f"evidence:danger:{self.frame_id}"],
                    "position": {"x": 140.0, "y": 60.0},
                    "intent_priority": 1000,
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
                    "materialization_id": "materialization:layer6n-dynamic-target",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                    "captured_at_monotonic": captured,
                }
            },
        }

    def provider(self, **kwargs) -> dict:
        if str(kwargs.get("phase", "") or "") == "controller_precheck":
            self._apply_pre_issue_mutation()
        return {
            "ok": True,
            "scene_state": self.scene(),
            "detail": "layer6n_dynamic_target_lifecycle",
        }


class _DynamicDryInputService:
    def __init__(self, world: _DynamicTargetWorld) -> None:
        self.world = world

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request) -> InputResult:
        self.world.input_requests.append(request)
        metadata = dict(getattr(request, "metadata", {}) or {})
        if (
            not self.world.effect_applied
            and str(getattr(request, "action", "") or "") in {"key_press", "key_down"}
            and str(metadata.get("semantic_action", "") or "") == "attack"
        ):
            self.world._apply_post_input_mutation()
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
            metadata={"layer6n_dynamic_target_fixture": True},
        )


def _run(*, pre_issue: str = "stable", post_input: str = "damage_a"):
    world = _DynamicTargetWorld(pre_issue=pre_issue, post_input=post_input)
    product = run_saved_blueprint_product(
        PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=_DynamicDryInputService(world),
            input_sleep_fn=lambda _seconds: None,
            input_now_ms=lambda: int(round(time.monotonic() * 1000.0)),
        ),
        max_steps=48,
        skip_wait=True,
    )
    return product, world


def _controller(product) -> dict:
    return dict(product.result.data_outputs["attack"]["controller_result"])


def test_layer6n_saved_blueprint_keeps_same_target_identity_when_target_moves_before_issue() -> None:
    product, world = _run(pre_issue="move_a", post_input="damage_a")
    controller = _controller(product)
    final_admission = dict(controller["last_final_admission"])

    assert product.result.visited[-2:] == ["attack", "done"]
    assert world.hp == {"a": 70, "b": 100}
    assert world.a_position == 180.0
    assert len(world.input_requests) > 0
    assert controller["ok"] is True
    assert controller["outcome"] == "success"
    assert controller["target_identity"] == "track:a"
    assert final_admission["admitted"] is True
    assert final_admission["latest_scene_checked"] is True
    assert final_admission["latest_scene_is_newer"] is True


def test_layer6n_saved_blueprint_cancels_before_input_when_bound_target_disappears() -> None:
    product, world = _run(pre_issue="disappear_a", post_input="damage_a")
    controller = _controller(product)

    assert product.result.visited[-2:] == ["attack", "failed"]
    assert world.hp == {"a": 100, "b": 100}
    assert world.input_requests == []
    assert controller["ok"] is False
    assert controller["outcome"] == "cancelled"
    assert controller["cancelled_before_issue"] is True
    assert controller["atomic_action_count"] == 0
    assert controller["final_admission_check_count"] == 0
    assert controller["reason"] == "BOUNDED_VERIFIED_ACTION_BOUND_TARGET_NOT_PRESENT_BEFORE_INPUT"


def test_layer6n_saved_blueprint_rejects_replacement_that_recycles_old_track_before_issue() -> None:
    product, world = _run(pre_issue="replace_a_recycle_track", post_input="damage_a")
    controller = _controller(product)

    assert product.result.visited[-2:] == ["attack", "failed"]
    assert world.a_entity_id == "enemy:replacement"
    assert world.a_track_id == "track:a"
    assert world.input_requests == []
    assert controller["outcome"] == "cancelled"
    assert controller["cancelled_before_issue"] is True
    assert controller["atomic_action_count"] == 0
    assert controller["reason"] == "BOUNDED_VERIFIED_ACTION_BOUND_TARGET_NOT_PRESENT_BEFORE_INPUT"


def test_layer6n_saved_blueprint_higher_priority_danger_preempts_target_bound_action_at_exact_issue() -> None:
    product, world = _run(pre_issue="danger_interrupt", post_input="damage_a")
    controller = _controller(product)
    final_admission = dict(controller["last_final_admission"])

    assert product.result.visited[-2:] == ["attack", "failed"]
    assert world.danger_visible is True
    assert world.input_requests == []
    assert controller["ok"] is False
    assert controller["outcome"] == "cancelled"
    assert controller["cancelled_before_issue"] is True
    assert controller["atomic_action_count"] == 0
    assert controller["final_admission_check_count"] == 1
    assert final_admission["admitted"] is False
    assert final_admission["reason"] == "higher_priority_candidate_available_at_issue"


def test_layer6n_saved_blueprint_post_action_move_of_same_instance_still_verifies_bound_target() -> None:
    product, world = _run(pre_issue="stable", post_input="move_and_damage_a")
    controller = _controller(product)
    semantic_result = controller["attempts"][0]["receipt"]["payload"]["semantic_action_result"]

    assert product.result.visited[-2:] == ["attack", "done"]
    assert world.hp == {"a": 70, "b": 100}
    assert world.a_position == 330.0
    assert controller["ok"] is True
    assert semantic_result["verification_ok"] is True
    assert semantic_result["diagnostics"]["after_target_present"] is True
    assert semantic_result["diagnostics"]["after_target_lineage_compatible"] is True


def test_layer6n_saved_blueprint_post_action_replacement_cannot_satisfy_old_bound_target() -> None:
    product, world = _run(
        pre_issue="stable",
        post_input="replace_a_recycle_track_damage_replacement",
    )
    controller = _controller(product)
    semantic_result = controller["attempts"][0]["receipt"]["payload"]["semantic_action_result"]

    assert product.result.visited[-2:] == ["attack", "failed"]
    assert world.a_entity_id == "enemy:replacement"
    assert world.a_track_id == "track:a"
    assert world.hp == {"a": 70, "b": 100}
    assert len(world.input_requests) > 0
    assert controller["ok"] is False
    assert controller["outcome"] == "failure"
    assert semantic_result["verification_ok"] is False
    assert semantic_result["before_value"] == 100
    assert semantic_result["after_value"] is None
    assert semantic_result["diagnostics"]["after_target_present"] is False
