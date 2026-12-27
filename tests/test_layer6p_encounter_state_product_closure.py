from __future__ import annotations

import ast
import copy
import time
from pathlib import Path
from typing import Any

from automation_studio.architecture_guard import guard_node_specs
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.encounter_state import (
    ACTIVE,
    COMPLETED,
    MEMBER_TEMPORARILY_LOST,
    NO_ENCOUNTER,
    EncounterState,
    reduce_encounter_state,
    verified_terminal_fact_from_controller_result,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from automation_studio.services.window_service import RectInfo, WindowInfo

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6p_encounter_state_product_closure",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6p_encounter_state_product_closure.blueprint_v2.json"
WINDOW_TITLE = "Automation Studio Layer 6P Deterministic Product Host"
FAKE_HWND = 6061
POLICY = {
    "schema_version": "encounter_policy_v0_1",
    "member_roles": ["enemy", "loot"],
    "transient_fact_paths": ["facts.danger"],
    "max_tracked_members": 16,
}


def _entity(entity_id: str, track_id: str, role: str, *, visible: bool = True) -> dict[str, Any]:
    return {
        "entity_id": entity_id,
        "track_id": track_id,
        "stable_identity": track_id,
        "role": role,
        "visible": visible,
        "confidence": 0.99,
        "position": {"x": 100.0, "y": 100.0},
        "evidence_ids": [f"e:{entity_id}"],
    }


def _scene(
    frame: int,
    *,
    entities: list[dict[str, Any]] | None = None,
    danger: bool = False,
    temporal: dict[str, Any] | None = None,
    captured: float | None = None,
    generation: int = 1,
) -> dict[str, Any]:
    captured_value = float(captured if captured is not None else 1000.0 + frame)
    scene = {
        "schema_version": "scene_state_v0_1",
        "fresh": True,
        "frame_id": f"frame:{frame}",
        "coordinate_space": "window_client",
        "observed_at_ms": 1000 + frame * 10,
        "facts": {"danger": danger},
        "entities": copy.deepcopy(entities or []),
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame:{frame}",
                "materialization_id": "materialization:layer6p",
                "source_generation": generation,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
                "captured_at_monotonic": captured_value,
            }
        },
    }
    if temporal is not None:
        scene["temporal_scene_state"] = copy.deepcopy(temporal)
    return scene


def _verified_controller_fact(entity: dict[str, Any], semantic_action: str, frame: int) -> dict[str, Any]:
    bound_target = {
        "schema_version": "semantic_action_target_binding_v0_1",
        "target_identity": entity["track_id"],
        "entity_id": entity["entity_id"],
        "track_id": entity["track_id"],
        "semantic_kind": entity["role"],
        "entity_role": entity["role"],
        "scene_identity": {
            "materialization_id": "materialization:layer6p",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
            "frame_id": f"frame:{max(1, frame - 1)}",
        },
    }
    result = {
        "controller_id": "semantic",
        "controller_kind": "bounded_verified_action",
        "status": "COMPLETED",
        "ok": True,
        "outcome": "success",
        "reason": "bounded_verified_action_post_observation_verified",
        "attempt_count": 1,
        "semantic_action": semantic_action,
        "bound_target": bound_target,
        "target_identity": entity["track_id"],
        "terminal_scene_frame_id": f"frame:{frame}",
        "input_clean": True,
        "attempts": [{"attempt": 1, "verified": True}],
    }
    return verified_terminal_fact_from_controller_result(result)


def _reduce(previous: EncounterState, scene: dict[str, Any], fact: dict[str, Any] | None = None, *, policy: dict[str, Any] | None = None):
    return reduce_encounter_state(
        previous_state=previous,
        scene_state=scene,
        verified_terminal_fact=fact or {},
        policy=policy or POLICY,
        run_id="run-a",
        reducer_node_id="encounter",
    )


def test_layer6p_pure_reducer_tracks_verified_enemy_loot_completion_and_new_encounter_generation() -> None:
    state = EncounterState()
    route_only = _reduce(state, _scene(1))
    assert route_only.ok is True
    assert route_only.state.lifecycle == NO_ENCOUNTER

    enemy = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(route_only.state, _scene(2, entities=[enemy]))
    assert started.state.lifecycle == ACTIVE
    assert started.state.generation == 1
    assert started.transition.transition_kind == "started"

    loot = _entity("loot:l", "track:l", "loot")
    after_attack = _reduce(
        started.state,
        _scene(3, entities=[loot]),
        _verified_controller_fact(enemy, "attack", 3),
    )
    assert after_attack.state.lifecycle == ACTIVE
    assert {item.target_identity for item in after_attack.state.completed_targets} == {"track:a"}
    assert {item.target_identity for item in after_attack.state.members} == {"track:a", "track:l"}

    completed = _reduce(
        after_attack.state,
        _scene(4),
        _verified_controller_fact(loot, "interact", 4),
    )
    assert completed.state.lifecycle == COMPLETED
    assert completed.transition.transition_kind == "completed"
    assert {item.target_identity for item in completed.state.completed_targets} == {"track:a", "track:l"}

    enemy_b = _entity("enemy:b", "track:b", "enemy")
    next_encounter = _reduce(completed.state, _scene(5, entities=[enemy_b]))
    assert next_encounter.state.lifecycle == ACTIVE
    assert next_encounter.state.generation == 2
    assert next_encounter.state.encounter_id != completed.state.encounter_id
    assert [item.target_identity for item in next_encounter.state.members] == ["track:b"]
    assert next_encounter.state.completed_targets == ()


def test_layer6p_temporary_loss_does_not_complete_and_exact_return_keeps_same_encounter() -> None:
    enemy = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy])).state
    temporary = {
        "temporarily_lost_tracks": [
            {"track_id": "track:a", "source_entity_id": "enemy:a", "role": "enemy"}
        ],
        "lost_tracks": [],
    }
    lost = _reduce(started, _scene(2, temporal=temporary))
    assert lost.state.lifecycle == ACTIVE
    assert lost.state.members[0].status == MEMBER_TEMPORARILY_LOST
    assert lost.state.completed_targets == ()

    returned = _reduce(lost.state, _scene(3, entities=[enemy]))
    assert returned.state.lifecycle == ACTIVE
    assert returned.state.encounter_id == started.encounter_id
    assert returned.state.generation == 1
    assert returned.state.members[0].status == "active"


def test_layer6p_disappearance_without_verified_terminal_fact_never_marks_completed() -> None:
    enemy = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy])).state
    missing = _reduce(started, _scene(2))
    assert missing.state.lifecycle == ACTIVE
    assert missing.state.completed_targets == ()
    assert missing.state.members[0].status != "completed"


def test_layer6p_recycled_track_id_cannot_inherit_completed_entity_identity() -> None:
    enemy_a = _entity("enemy:a", "track:slot", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy_a])).state
    completed = _reduce(started, _scene(2), _verified_controller_fact(enemy_a, "attack", 2)).state
    assert completed.lifecycle == COMPLETED

    enemy_b = _entity("enemy:b", "track:slot", "enemy")
    next_encounter = _reduce(completed, _scene(3, entities=[enemy_b])).state
    assert next_encounter.generation == 2
    assert next_encounter.members[0].entity_id == "enemy:b"
    assert next_encounter.members[0].status == "active"
    assert next_encounter.completed_targets == ()


def test_layer6p_same_or_stale_scene_fails_closed_without_revision_increment() -> None:
    enemy = _entity("enemy:a", "track:a", "enemy")
    first_scene = _scene(1, entities=[enemy])
    started = _reduce(EncounterState(), first_scene).state
    replay = _reduce(started, copy.deepcopy(first_scene))
    assert replay.ok is False
    assert replay.detail == "ENCOUNTER_STATE_STRICTLY_NEWER_SCENE_REQUIRED"
    assert replay.state.revision == started.revision
    assert replay.state.to_dict() == started.to_dict()


def test_layer6p_member_budget_fails_closed_instead_of_evicting_old_members() -> None:
    policy = {**POLICY, "max_tracked_members": 1}
    scene = _scene(
        1,
        entities=[
            _entity("enemy:a", "track:a", "enemy"),
            _entity("enemy:b", "track:b", "enemy"),
        ],
    )
    result = _reduce(EncounterState(), scene, policy=policy)
    assert result.ok is False
    assert result.detail == "ENCOUNTER_MEMBER_BUDGET_EXCEEDED"
    assert result.state.revision == 0
    assert result.state.members == ()



def test_layer6p_danger_is_transient_context_and_does_not_create_encounter_by_itself() -> None:
    result = _reduce(EncounterState(), _scene(1, danger=True))
    assert result.ok is True
    assert result.state.lifecycle == NO_ENCOUNTER
    assert result.state.generation == 0
    assert result.state.transient_conditions == ("facts.danger",)


def test_layer6p_completed_encounter_stays_closed_through_transient_gap_then_new_member_starts_clean_generation() -> None:
    enemy_a = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy_a])).state
    completed = _reduce(started, _scene(2), _verified_controller_fact(enemy_a, "attack", 2)).state
    assert completed.lifecycle == COMPLETED
    assert completed.generation == 1

    danger_gap = _reduce(completed, _scene(3, danger=True)).state
    assert danger_gap.lifecycle == COMPLETED
    assert danger_gap.generation == 1
    assert danger_gap.encounter_id == completed.encounter_id
    assert danger_gap.transient_conditions == ("facts.danger",)

    enemy_b = _entity("enemy:b", "track:b", "enemy")
    next_encounter = _reduce(danger_gap, _scene(4, entities=[enemy_b])).state
    assert next_encounter.lifecycle == ACTIVE
    assert next_encounter.generation == 2
    assert next_encounter.encounter_id != completed.encounter_id
    assert [item.target_identity for item in next_encounter.members] == ["track:b"]
    assert next_encounter.completed_targets == ()


def test_layer6p_active_encounter_source_generation_change_fails_closed_without_mutation() -> None:
    enemy = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy], generation=1)).state
    changed = _reduce(started, _scene(2, entities=[enemy], generation=2))
    assert changed.ok is False
    assert changed.detail == "ENCOUNTER_STATE_ACTIVE_SOURCE_LINEAGE_CHANGED"
    assert changed.state.to_dict() == started.to_dict()


def test_layer6p_verified_terminal_fact_with_incompatible_target_lineage_cannot_complete_member() -> None:
    enemy = _entity("enemy:a", "track:a", "enemy")
    started = _reduce(EncounterState(), _scene(1, entities=[enemy])).state
    fact = _verified_controller_fact(enemy, "attack", 2)
    fact["target"]["scene_identity"]["source_generation"] = 99
    result = _reduce(started, _scene(2), fact)
    assert result.ok is True
    assert result.state.lifecycle == ACTIVE
    assert result.state.completed_targets == ()
    assert result.state.members[0].status != "completed"

def test_layer6p_nodespec_and_source_have_no_encounter_execution_authority_or_toy_promotion() -> None:
    spec = default_registry().get("orchestrator.encounter_state_reducer")
    assert spec.runtime.op == "encounter_state_reducer"
    assert "pure_state_reducer" in spec.capabilities
    assert "no_input" in spec.capabilities
    assert "no_capture" in spec.capabilities
    assert "no_arbitration" in spec.capabilities
    assert "no_controller_selection" in spec.capabilities
    guard = guard_node_specs(default_registry())
    assert not [item for item in guard.errors if item.code == "NODESPEC_OUTPUT_UNCONSUMABLE"]

    path = ROOT / "automation_studio" / "encounter_state.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imports = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    text = path.read_text(encoding="utf-8")
    assert not any("InputService" in name or "ui_qt" in name for name in imports)
    assert "ToyInputOwnership" not in text
    assert "boss_alpha" not in text
    assert "phase_1" not in text
    assert "EnemyController" not in text
    assert "EncounterRunner" not in text


class _WindowService:
    def __init__(self) -> None:
        self.info = WindowInfo(
            hwnd=FAKE_HWND,
            title=WINDOW_TITLE,
            rect=RectInfo(100, 100, 1100, 700),
            client_rect=RectInfo(100, 100, 1100, 700),
            class_name="Layer6PDeterministicWindow",
            extended_frame_rect=RectInfo(100, 100, 1100, 700),
            dpi=96,
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd or 0) == FAKE_HWND else None

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


class _World:
    def __init__(self) -> None:
        self.player_x = 100.0
        self.target_x = 548.5
        self.frame_index = 0
        self.latest_scene: dict[str, Any] = {}
        self.prefetched_scene: dict[str, Any] = {}
        self.enemy_triggered = False
        self.enemy_visible = False
        self.enemy_hp = 100
        self.second_enemy_triggered = False
        self.second_enemy_visible = False
        self.second_enemy_hp = 100
        self.loot_visible = False
        self.loot_collected = False
        self.danger_triggered = False
        self.danger = False
        self.semantic_actions: list[str] = []

    def _scene(self) -> dict[str, Any]:
        self.frame_index += 1
        captured = time.monotonic()
        now_ms = int(round(captured * 1000.0))
        entities: list[dict[str, Any]] = []
        if self.enemy_triggered:
            entities.append({
                **_entity("enemy:a", "track:enemy:a", "enemy", visible=self.enemy_visible),
                "last_seen_ms": now_ms,
                "intent_priority": 100,
                "hp": int(self.enemy_hp),
            })
        if self.second_enemy_triggered:
            entities.append({
                **_entity("enemy:b", "track:enemy:b", "enemy", visible=self.second_enemy_visible),
                "last_seen_ms": now_ms,
                "intent_priority": 100,
                "hp": int(self.second_enemy_hp),
            })
        if self.loot_visible or self.loot_collected:
            entities.append({
                **_entity("loot:l", "track:loot:l", "loot", visible=self.loot_visible),
                "last_seen_ms": now_ms,
                "intent_priority": 80,
                "collected": bool(self.loot_collected),
            })
        scene = {
            "schema_version": "scene_state_v0_1",
            "fresh": True,
            "frame_id": f"frame:{self.frame_index}",
            "coordinate_space": "window_client",
            "observed_at_ms": now_ms,
            "expires_at_ms": now_ms + 2000,
            "facts": {"danger": bool(self.danger)},
            "route_progress": {
                "route_id": "route_main",
                "completed_waypoint_ids": [],
                "blocked_waypoint_ids": [],
                "recovery_requested": False,
            },
            "player": {"position": {"x": float(self.player_x), "y": 175.5}},
            "entities": entities,
            "evidence_ids": [f"evidence:frame:{self.frame_index}"],
            "perception": {
                "frame_manifest": {
                    "frame_id": f"frame:{self.frame_index}",
                    "materialization_id": "materialization:layer6p",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                    "captured_at_monotonic": captured,
                }
            },
        }
        self.latest_scene = copy.deepcopy(scene)
        return scene

    def provider(self, **kwargs: Any) -> dict[str, Any]:
        phase = str(kwargs.get("phase", "") or "")
        node = kwargs.get("node")
        is_scene_source = not phase and str(getattr(node, "spec", "") or "") == "orchestrator.scene_state_source"
        if is_scene_source and self.prefetched_scene:
            scene = copy.deepcopy(self.prefetched_scene)
            self.prefetched_scene = {}
            self.latest_scene = copy.deepcopy(scene)
            return {"ok": True, "scene_state": scene, "detail": "layer6p_prefetched_scene_handoff"}
        return {"ok": True, "scene_state": self._scene(), "detail": f"layer6p_{phase or 'scene_source'}"}

    def peek_latest_scene_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.latest_scene)

    def retain_latest_scene_state_for_next_provider(self, scene_state: Any = None) -> bool:
        if not isinstance(scene_state, dict) or not self.latest_scene:
            return False
        if str(scene_state.get("frame_id", "") or "") != str(self.latest_scene.get("frame_id", "") or ""):
            return False
        self.prefetched_scene = copy.deepcopy(scene_state)
        return True

    def apply_input(self, request: Any) -> None:
        action = str(getattr(request, "action", "") or "")
        key = str(getattr(request, "key", "") or "").lower()
        metadata = dict(getattr(request, "metadata", {}) or {})
        semantic = str(metadata.get("semantic_action", "") or "")
        if semantic:
            self.semantic_actions.append(semantic)
        if action == "key_down" and key == "d":
            if not self.enemy_triggered:
                self.player_x += 44.0
                self.enemy_triggered = True
                self.enemy_visible = True
            elif self.loot_collected and not self.danger_triggered:
                self.player_x += 44.0
                self.danger_triggered = True
                self.danger = True
            elif self.danger_triggered and not self.danger and not self.second_enemy_triggered:
                self.player_x += 44.0
                self.second_enemy_triggered = True
                self.second_enemy_visible = True
            else:
                self.player_x += 84.0
        elif action == "key_down" and key == "a":
            self.player_x -= 84.0
        elif action == "key_press" and key == "j":
            if self.second_enemy_visible:
                self.second_enemy_hp = 0
                self.second_enemy_visible = False
            else:
                self.enemy_hp = 0
                self.enemy_visible = False
                self.loot_visible = True
        elif action == "key_press" and key == "e":
            self.loot_collected = True
            self.loot_visible = False
        elif action == "key_press" and key == "space":
            self.danger = False


class _InputService(InputService):
    def __init__(self, world: _World) -> None:
        super().__init__()
        self.world = world
        orig_backends = dict(self._backends)
        self._backends = {"dry_run": self._backends["dry_run"]}
        owner = self
        for backend_id, orig in orig_backends.items():
            if backend_id == "dry_run":
                continue
            class _Backend(InputBackend):
                name = backend_id
                def execute(self, request: Any) -> InputResult:
                    return owner._deliver(request)
            backend = _Backend()
            if hasattr(orig, "preflight_transport_settings"):
                backend.preflight_transport_settings = orig.preflight_transport_settings
            self.register_backend(backend)

    def _deliver(self, request: Any) -> InputResult:
        self.world.apply_input(request)
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0),
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
            metadata={"layer6p_deterministic_fixture": True},
        )


class _Service(CanonicalApplicationRunService):
    def __init__(self) -> None:
        super().__init__()
        self.world = _World()
        self.window_service = _WindowService()
        self.input_service = _InputService(self.world)

    def _build_application_services(self, _request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        return RuntimeServiceBundle(
            scene_state_provider=self.world.provider,
            input_window_service=self.window_service,
            input_service=self.input_service,
            input_sleep_fn=lambda _seconds: None,
            input_now_ms=lambda: int(time.time() * 1000.0),
        )


def _request(run_id: str) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=PROJECT,
        max_steps=240,
        run_timeout_ms=30_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        requested_run_id=run_id,
        source_surface="layer6p_focused_deterministic_product_gate",
        event_retention=512,
    )


def test_layer6p_saved_blueprint_compiles_encounter_reducer_as_normal_state_node_without_new_runner_semantics() -> None:
    project = load_blueprint_v2(PROJECT)
    report = validate_blueprint_v2(project, default_registry(), source_path=PROJECT)
    assert report.errors == []
    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    reducer = plan.node_map()["encounter"]
    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert plan.meta.get("runtime_plan_handbuilt") is False
    assert reducer.op == "encounter_state_reducer"
    assert reducer.input_bindings["scene_state"].source_node == "scene_source"
    assert reducer.input_bindings["verified_terminal_fact"].source_node == "semantic"
    assert plan.node_map()["decision_stack"].input_bindings["encounter_state"].source_node == "encounter"
    assert reducer.params["encounter_policy"]["max_tracked_members"] == 16


def test_layer6p_canonical_product_completes_e1_then_starts_clean_e2_in_the_same_saved_blueprint_run() -> None:
    service = _Service()
    outcome = service.run(_request("layer6p-product-e1-e2"))
    result = outcome.result
    assert result is not None, outcome.receipt.to_dict()
    assert outcome.receipt.ok is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    # One canonical run must revisit the same reducer often enough to complete
    # E1 (enemy A -> loot L), remain completed through the danger-only gap,
    # start E2 for enemy B, complete E2, then resume route execution.
    assert result.visited.count("encounter") >= 8

    state = dict(result.data_outputs["encounter"]["encounter_state"])
    assert state["lifecycle"] == COMPLETED
    assert state["generation"] == 2
    assert state["encounter_id"] == "encounter:layer6p-product-e1-e2:encounter:2"
    # E2 is a fresh live-state generation.  E1's enemy/loot completion summaries
    # must not leak into the new encounter snapshot.
    assert {item["target_identity"] for item in state["completed_targets"]} == {"track:enemy:b"}
    assert {item["target_identity"] for item in state["members"]} == {"track:enemy:b"}
    assert all(item["status"] == "completed" for item in state["members"])

    semantic_sequence = [
        action for action in service.world.semantic_actions
        if action in {"attack", "interact", "dodge"}
    ]
    assert semantic_sequence == ["attack", "interact", "dodge", "attack"]
    assert service.world.second_enemy_triggered is True
    assert service.world.second_enemy_hp == 0
    assert service.world.player_x >= service.world.target_x - 72.0

    semantic_fact = dict(result.data_outputs["semantic"]["verified_terminal_fact"])
    assert semantic_fact["verified"] is True
    assert semantic_fact["target"]["entity_id"] == "enemy:b"

    input_runtime = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    assert input_runtime.get("input_clean") is True
    assert input_runtime.get("closed") is True
    assert input_runtime.get("held_keys") == []
    assert input_runtime.get("held_mouse_buttons") == []


def test_layer6p_runner_state_is_run_scoped_and_new_run_does_not_inherit_prior_encounter_identity() -> None:
    first_service = _Service()
    first = first_service.run(_request("layer6p-run-a"))
    second_service = _Service()
    second = second_service.run(_request("layer6p-run-b"))
    assert first.result is not None and second.result is not None
    first_state = first.result.data_outputs["encounter"]["encounter_state"]
    second_state = second.result.data_outputs["encounter"]["encounter_state"]
    assert first_state["generation"] == second_state["generation"] == 2
    assert first_state["encounter_id"] == "encounter:layer6p-run-a:encounter:2"
    assert second_state["encounter_id"] == "encounter:layer6p-run-b:encounter:2"
    assert first_state["encounter_id"] != second_state["encounter_id"]
