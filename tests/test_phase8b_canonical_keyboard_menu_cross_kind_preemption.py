from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.nodes.builtin import default_registry
from automation_studio.real_toy_cross_kind_preemption_v4229 import SimulatedPreemptionWorld
from automation_studio.runner_managed_controller_task_v4210 import RunnerManagedMoveToExecutor
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_real_toy_moveto_v4209 import SemanticInputDriver
from automation_studio.services.input_service import InputService

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "phase8b_canonical_keyboard_menu_cross_kind_preemption",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

PREISSUE_BLUEPRINT = Path("examples/canonical_keyboard_menu_preissue_preemption.blueprint_v2.json")
ISSUED_BLUEPRINT = Path("examples/reactive_real_toy_moveto_atomic_preemption.blueprint_v2.json")


class _FakePyAutoGui:
    PAUSE = 0.0
    FAILSAFE = False

    def __init__(self) -> None:
        self.key_down_calls: list[str] = []

    def keyDown(self, key: str) -> None:  # pragma: no cover - must not be reached
        self.key_down_calls.append(str(key))


class _PreissueSceneProvider:
    def __init__(self) -> None:
        self.calls = 0
        start = time.monotonic()
        self.normal_scene = self._scene(frame_id=1, captured_at=start, emergency=False)
        self.emergency_scene = self._scene(frame_id=2, captured_at=start + 0.01, emergency=True)

    @staticmethod
    def _scene(*, frame_id: int, captured_at: float, emergency: bool) -> dict[str, Any]:
        entities: list[dict[str, Any]] = [
            {
                "entity_id": "entity:normal",
                "track_id": "track:normal",
                "stable_identity": "track:normal",
                "visible": True,
                "confidence": 0.95,
                "first_seen_ms": int(captured_at * 1000.0),
                "position": {"x": 10.0, "y": 10.0},
                "source_observer_ids": ["normal_keyboard"],
            }
        ]
        if emergency:
            entities.append(
                {
                    "entity_id": "entity:emergency",
                    "track_id": "track:emergency",
                    "stable_identity": "track:emergency",
                    "visible": True,
                    "confidence": 0.99,
                    "first_seen_ms": int(captured_at * 1000.0),
                    "position": {"x": 20.0, "y": 20.0},
                    "source_observer_ids": ["emergency_menu"],
                }
            )
        return {
            "frame_id": str(frame_id),
            "fresh": True,
            "observed_at_ms": int(captured_at * 1000.0),
            "expires_at_ms": int(captured_at * 1000.0) + 2000,
            "coordinate_space": "window_client",
            "entities": entities,
            "perception": {
                "frame_manifest": {
                    "frame_id": frame_id,
                    "captured_at_monotonic": captured_at,
                    "materialization_id": "phase8b:preissue-provider",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                }
            },
        }

    def provide(self, **_kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {
            "ok": True,
            "scene_state": self.normal_scene,
            "detail": "phase8b_initial_normal_keyboard_scene",
            "diagnostics": {"provider_business_orchestration": False},
        }

    def peek_latest_scene_state(self) -> dict[str, Any]:
        return self.emergency_scene


def _authorization(run_id: str) -> dict[str, Any]:
    now_ms = int(time.time() * 1000.0)
    return {
        "authorization_id": f"authorization:{run_id}",
        "policy_id": "phase8b:keyboard-preissue",
        "run_id": run_id,
        "operator_confirmed": True,
        "emergency_stop_armed": True,
        "human_takeover_priority": True,
        "allowed_actions": ["key_down"],
        "max_actions": 4,
        "issued_at_ms": now_ms - 1000,
        "expires_at_ms": now_ms + 5000,
        "max_total_duration_ms": 5000,
        "max_actions_per_second": 20,
        "max_action_burst": 2,
    }


def _event_index(entries: list[dict[str, Any]], event: str, *, after: int = -1) -> int:
    for index, item in enumerate(entries):
        if index > after and item.get("event") == event:
            return index
    return -1


def test_phase8b_preissue_blueprint_is_normal_saved_blueprint_with_keyboard_action_target() -> None:
    project = load_blueprint_v2(PREISSUE_BLUEPRINT)
    validation = validate_blueprint_v2(project, default_registry())
    compiled = compile_saved_blueprint_product(PREISSUE_BLUEPRINT)

    assert validation.ok, validation.errors
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False
    key_down = compiled.plan.node_map()["key_down"]
    assert key_down.input_bindings["target"].source_node == "admission"
    assert key_down.input_bindings["target"].source_port == "action_target"
    assert key_down.input_bindings["supervised_desktop_io_policy"].resource_id
    assert key_down.input_bindings["output_transport"].resource_id


def test_canonical_unissued_keyboard_dispatch_is_cancelled_before_issue_by_newer_emergency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakePyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    provider = _PreissueSceneProvider()
    run_id = "phase8b-preissue-canonical"

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=PREISSUE_BLUEPRINT,
            max_steps=64,
            requested_run_id=run_id,
        ),
        services=RuntimeServiceBundle(
            scene_state_provider=provider.provide,
            input_service=InputService(),
            supervised_desktop_authorization=_authorization(run_id),
            input_now_ms=lambda: int(time.time() * 1000.0),
        ),
        detailed_view_projection=False,
        event_retention=64,
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.standard_compiler is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert outcome.result is not None
    assert outcome.result.visited[-2:] == ["key_down", "cancelled"]
    input_result = outcome.result.input_results["key_down"]
    metadata = input_result["metadata"]
    assert metadata["dispatch_phase"] == "CANCELLED_BEFORE_ISSUE"
    assert metadata["input_not_issued"] is True
    assert metadata["output_dispatch_lifecycle"]["issued_at_monotonic"] is None
    assert metadata["output_dispatch_final_admission"]["reason"] == "higher_priority_candidate_available_at_issue"
    assert fake.key_down_calls == []

    summary = outcome.service_diagnostics["supervised_desktop_io"]
    assert summary["input_clean"] is True
    assert summary["held_keys"] == []
    assert summary["held_mouse_buttons"] == []
    assert summary["dispatch_final_admission"]["cancelled_before_issue_count"] == 1

    entries = outcome.view_model.run_trace.to_dict()["entries"]
    event_names = [item["event"] for item in entries]
    assert "output_dispatch_cancelled_before_issue" in event_names
    assert event_names.count("run_finished") == 1


def test_canonical_issued_held_key_is_released_before_atomic_menu_replacement() -> None:
    world = SimulatedPreemptionWorld()
    driver = SemanticInputDriver(
        profile=default_wasd_game_control_profile(),
        owner="phase8b-issued-owner",
        real_input=False,
        sleep_fn=time.sleep,
        after_pulse=world.on_pulse,
    )
    controller = RunnerManagedMoveToExecutor(
        scene_source=world,
        input_sink=driver,
        now_ms=lambda: int(world.move_world.current_ms),
    )
    atomic = SemanticActionExecutor(
        profile=default_wasd_game_control_profile(),
        input_sink=driver,
        scene_state_provider=world.provider,
        sleep_fn=time.sleep,
    )

    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=ISSUED_BLUEPRINT,
            max_steps=240,
            requested_run_id="phase8b-issued-canonical",
        ),
        services=RuntimeServiceBundle(
            controller_task_executor=controller,
            controller_task_real_input=False,
            goal_dispatch_executor=atomic,
            goal_dispatch_executor_real_input=False,
            scene_state_provider=world.provider,
        ),
        detailed_view_projection=False,
        event_retention=128,
    )

    assert outcome.receipt.ok is True
    assert outcome.receipt.standard_compiler is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert driver.input_clean is True
    assert world.menu_open is True
    assert atomic.invocation_count == 1

    receipts = driver.receipts
    down_index = next(
        index
        for index, item in enumerate(receipts)
        if item.get("semantic_action") in {"move_left", "move_right"}
        and item.get("phase") == "key_down"
    )
    release_index = next(
        index
        for index, item in enumerate(receipts)
        if index > down_index
        and item.get("semantic_action") in {"move_left", "move_right"}
        and item.get("phase") in {"key_up", "terminal_release"}
    )
    menu_index = next(
        index
        for index, item in enumerate(receipts)
        if item.get("semantic_action") == "open_menu"
        and item.get("phase") == "key_down"
    )
    assert down_index < release_index < menu_index

    entries = outcome.view_model.run_trace.to_dict()["entries"]
    cancellation_index = _event_index(entries, "inflight_task_cancellation_requested")
    ownership_release_index = _event_index(entries, "inflight_task_input_ownership_released")
    barrier_index = _event_index(entries, "replacement_dispatch_barrier_opened")
    replacement_dispatch_index = _event_index(entries, "active_goal_dispatch_started", after=barrier_index)
    assert 0 <= cancellation_index < ownership_release_index < barrier_index < replacement_dispatch_index
    assert [item["event"] for item in entries].count("run_finished") == 1
    assert outcome.result is not None
    assert outcome.result.inflight_task["active_task_count"] == 0
    assert outcome.result.inflight_task["shutdown"]["ok"] is True


def test_emergency_clear_invalidates_old_intent_and_rearbitrates_from_fresh_scene() -> None:
    rules = [
        {
            "rule_id": "normal",
            "for_each": {
                "path": "entities",
                "as": "entity",
                "where": [{"path": "entity.semantic_kind", "operator": "eq", "expected": "normal_keyboard"}],
            },
            "candidate": {
                "intent_kind": "semantic.keyboard_hold",
                "semantic_kind": "normal_keyboard",
                "priority": 10,
                "retention_policy": "target_must_be_present",
            },
        },
        {
            "rule_id": "emergency",
            "for_each": {
                "path": "entities",
                "as": "entity",
                "where": [{"path": "entity.semantic_kind", "operator": "eq", "expected": "emergency_menu"}],
            },
            "candidate": {
                "intent_kind": "semantic.menu_emergency",
                "semantic_kind": "emergency_menu",
                "priority": 300,
                "retention_policy": "target_must_be_present",
            },
        },
    ]

    def scene(frame: int, emergency: bool) -> dict[str, Any]:
        entities: list[dict[str, Any]] = [
            {
                "entity_id": "normal",
                "track_id": "normal",
                "visible": True,
                "confidence": 1.0,
                "semantic_kind": "normal_keyboard",
                "position": {"x": 1.0, "y": 1.0},
            }
        ]
        if emergency:
            entities.append(
                {
                    "entity_id": "emergency",
                    "track_id": "emergency",
                    "visible": True,
                    "confidence": 1.0,
                    "semantic_kind": "emergency_menu",
                    "position": {"x": 2.0, "y": 2.0},
                }
            )
        return {
            "frame_id": str(frame),
            "fresh": True,
            "observed_at_ms": 1000 + frame,
            "expires_at_ms": 5000,
            "coordinate_space": "toy_state",
            "entities": entities,
            "perception": {
                "frame_manifest": {
                    "frame_id": frame,
                    "materialization_id": "phase8b:fresh-clear",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "toy_state",
                }
            },
        }

    emergency_scene = scene(1, True)
    emergency_candidates = evaluate_declarative_candidate_rules(emergency_scene, rules, now_ms=1100)
    emergency = arbitrate_intent_candidates(
        emergency_candidates.candidates,
        now_ms=1100,
        scene_fresh=True,
        current_scene_state=emergency_scene,
    )
    assert emergency.active_intent is not None
    assert emergency.active_intent.semantic_kind == "emergency_menu"

    cleared_scene = scene(2, False)
    cleared_candidates = evaluate_declarative_candidate_rules(cleared_scene, rules, now_ms=1200)
    recovered = arbitrate_intent_candidates(
        cleared_candidates.candidates,
        now_ms=1200,
        scene_fresh=True,
        current_active_intent=emergency.active_intent,
        current_scene_state=cleared_scene,
    )

    assert recovered.active_intent is not None
    assert recovered.active_intent.semantic_kind == "normal_keyboard"
    assert recovered.invalidated_intent_id == emergency.active_intent.intent_id
    assert recovered.arbitration_revision != emergency.arbitration_revision
    assert recovered.active_intent.scene_identity["frame_id"] == "2"
    assert recovered.active_intent.target_identity == "normal"
