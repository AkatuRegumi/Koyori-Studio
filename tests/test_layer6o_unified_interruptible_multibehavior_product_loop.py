from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.intent_freshness_composition import validate_intent_freshness_composition
from automation_studio.nodes.builtin import default_registry
from automation_studio.scene_state_source import compare_scene_state_recency
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from automation_studio.services.window_service import RectInfo, WindowInfo

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "layer6o_unified_interruptible_multibehavior_product_loop",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "examples" / "layer6o_unified_interruptible_multibehavior_product_loop.blueprint_v2.json"
WINDOW_TITLE = "Automation Studio Layer 6O Deterministic Product Host"
FAKE_HWND = 6060


class _WindowService:
    def __init__(self) -> None:
        self.info = WindowInfo(
            hwnd=FAKE_HWND,
            title=WINDOW_TITLE,
            rect=RectInfo(100, 100, 1100, 700),
            client_rect=RectInfo(100, 100, 1100, 700),
            class_name="Layer6ODeterministicWindow",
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
    def __init__(self, *, allow_prefetch: bool = True, replay_same_on_second_source: bool = False) -> None:
        self.allow_prefetch = bool(allow_prefetch)
        self.replay_same_on_second_source = bool(replay_same_on_second_source)
        self.player_x = 100.0
        self.target_x = 548.5
        self.frame_index = 0
        self.latest_scene: dict[str, Any] = {}
        self.prefetched_scene: dict[str, Any] = {}
        self.first_scene_source_scene: dict[str, Any] = {}
        self.scene_source_calls = 0
        self.scene_source_frame_ids: list[str] = []
        self.provider_phases: list[str] = []
        self.prefetch_attempts = 0
        self.prefetch_successes = 0
        self.prefetch_consumed = 0
        self.requests: list[Any] = []
        self.semantic_actions: list[str] = []

        self.enemy_triggered = False
        self.enemy_visible = False
        self.enemy_hp = 100
        self.loot_visible = False
        self.loot_collected = False
        self.danger_triggered = False
        self.danger = False

    def _scene(self) -> dict[str, Any]:
        self.frame_index += 1
        captured = time.monotonic()
        now_ms = int(round(captured * 1000.0))
        entities: list[dict[str, Any]] = []
        if self.enemy_triggered:
            entities.append(
                {
                    "entity_id": "enemy:a",
                    "track_id": "track:enemy:a",
                    "stable_identity": "track:enemy:a",
                    "role": "enemy",
                    "visible": bool(self.enemy_visible),
                    "confidence": 0.98,
                    "last_seen_ms": now_ms,
                    "evidence_ids": [f"evidence:enemy:{self.frame_index}"],
                    "position": {"x": 240.0, "y": 120.0},
                    "intent_priority": 100,
                    "hp": int(self.enemy_hp),
                }
            )
        if self.loot_visible or self.loot_collected:
            entities.append(
                {
                    "entity_id": "loot:l",
                    "track_id": "track:loot:l",
                    "stable_identity": "track:loot:l",
                    "role": "loot",
                    "visible": bool(self.loot_visible),
                    "confidence": 0.97,
                    "last_seen_ms": now_ms,
                    "evidence_ids": [f"evidence:loot:{self.frame_index}"],
                    "position": {"x": 270.0, "y": 120.0},
                    "intent_priority": 80,
                    "collected": bool(self.loot_collected),
                }
            )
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
                    "materialization_id": "materialization:layer6o",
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
        self.provider_phases.append(phase or "scene_source")
        node = kwargs.get("node")
        is_scene_source = not phase and str(getattr(node, "spec", "") or "") == "orchestrator.scene_state_source"
        if is_scene_source:
            self.scene_source_calls += 1
            if self.replay_same_on_second_source and self.scene_source_calls == 2 and self.first_scene_source_scene:
                scene = copy.deepcopy(self.first_scene_source_scene)
                self.scene_source_frame_ids.append(str(scene.get("frame_id", "")))
                return {"ok": True, "scene_state": scene, "detail": "intentional_stale_replay"}
            if self.prefetched_scene:
                scene = copy.deepcopy(self.prefetched_scene)
                self.prefetched_scene = {}
                self.prefetch_consumed += 1
                self.latest_scene = copy.deepcopy(scene)
                self.scene_source_frame_ids.append(str(scene.get("frame_id", "")))
                return {"ok": True, "scene_state": scene, "detail": "layer6o_prefetched_scene_handoff"}
        scene = self._scene()
        if is_scene_source:
            if not self.first_scene_source_scene:
                self.first_scene_source_scene = copy.deepcopy(scene)
            self.scene_source_frame_ids.append(str(scene.get("frame_id", "")))
        return {"ok": True, "scene_state": scene, "detail": f"layer6o_{phase or 'scene_source'}"}

    def peek_latest_scene_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.latest_scene)

    def retain_latest_scene_state_for_next_provider(self, scene_state: Any = None) -> bool:
        self.prefetch_attempts += 1
        if not self.allow_prefetch or not isinstance(scene_state, dict) or not self.latest_scene:
            return False
        if str(scene_state.get("frame_id", "") or "") != str(self.latest_scene.get("frame_id", "") or ""):
            return False
        self.prefetched_scene = copy.deepcopy(scene_state)
        self.prefetch_successes += 1
        return True

    def apply_input(self, request: Any) -> None:
        action = str(getattr(request, "action", "") or "")
        key = str(getattr(request, "key", "") or "").lower()
        metadata = dict(getattr(request, "metadata", {}) or {})
        semantic = str(metadata.get("semantic_action", "") or "")
        self.requests.append(request)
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
            else:
                self.player_x += 84.0
        elif action == "key_down" and key == "a":
            self.player_x -= 84.0
        elif action == "key_press" and key == "j":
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
            metadata={"layer6o_deterministic_fixture": True},
        )


class _Service(CanonicalApplicationRunService):
    def __init__(self, *, allow_prefetch: bool = True, replay_same_on_second_source: bool = False) -> None:
        super().__init__()
        self.world = _World(
            allow_prefetch=allow_prefetch,
            replay_same_on_second_source=replay_same_on_second_source,
        )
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
        max_steps=220,
        run_timeout_ms=30_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        requested_run_id=run_id,
        source_surface="layer6o_focused_deterministic_product_gate",
        event_retention=512,
    )


def test_layer6o_saved_blueprint_compiles_one_unified_candidate_pool_and_two_existing_controller_families() -> None:
    compiled = compile_saved_blueprint_product(PROJECT)
    plan = compiled.plan
    project = load_blueprint_v2(PROJECT)

    assert plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert plan.meta.get("runtime_plan_handbuilt") is False
    assert plan.node_map()["scene_source"].params["require_strictly_newer_on_reentry"] is True
    assert plan.node_map()["continuous"].op == "controller_task"
    assert plan.node_map()["semantic"].op == "controller_task"
    assert plan.node_map()["continuous"].input_bindings["action_target"].source_node == "admission"
    assert plan.node_map()["semantic"].input_bindings["semantic_action_request"].source_node == "admission"
    assert validate_intent_freshness_composition(project, default_registry()) == ()
    assert not any(
        token in PROJECT.read_text(encoding="utf-8")
        for token in ("EnemyController", "LootController", "RouteInterruptManager", "RuntimeSession")
    )


def test_layer6o_freshness_guard_rejects_controller_terminal_reentry_that_bypasses_scene_source() -> None:
    project = load_blueprint_v2(PROJECT)
    broken = copy.deepcopy(project)
    edge = next(item for item in broken.edges if item.id == "e_semantic_success_cycle")
    edge.dst_node = "arbiter"
    edge.dst_port = "exec_in"

    report = validate_blueprint_v2(broken, default_registry(), source_path=PROJECT)
    assert any("INTENT_CONTROLLER_REOBSERVATION_LINEAGE_INVALID" in item for item in report.errors)


def test_scene_state_recency_accepts_equal_timestamp_distinct_frame_but_rejects_same_or_older_observation() -> None:
    world = _World()
    first = world._scene()
    second = world._scene()
    second["perception"]["frame_manifest"]["captured_at_monotonic"] = first["perception"]["frame_manifest"]["captured_at_monotonic"]
    same = copy.deepcopy(first)
    older = copy.deepcopy(second)
    older["perception"]["frame_manifest"]["captured_at_monotonic"] = first["perception"]["frame_manifest"]["captured_at_monotonic"] - 0.5

    assert compare_scene_state_recency(first, second).is_newer is True
    assert compare_scene_state_recency(first, same).is_newer is False
    assert compare_scene_state_recency(first, older).is_newer is False


def test_layer6o_canonical_product_runs_route_enemy_loot_danger_route_through_one_runner_and_fresh_rearbitration() -> None:
    service = _Service()
    outcome = service.run(_request("layer6o-route-enemy-loot-danger-route"))
    result = outcome.result
    assert result is not None, outcome.receipt.to_dict()

    expected = [
        "start", "cycle", "scene_source", "decision_stack", "arbiter", "admission", "continuous",
        "cycle", "scene_source", "decision_stack", "arbiter", "admission", "semantic",
        "cycle", "scene_source", "decision_stack", "arbiter", "admission", "semantic",
        "cycle", "scene_source", "decision_stack", "arbiter", "admission", "continuous",
        "cycle", "scene_source", "decision_stack", "arbiter", "admission", "semantic",
        "cycle", "scene_source", "decision_stack", "arbiter", "admission", "continuous", "done",
    ]
    assert result.visited == expected
    assert outcome.receipt.ok is True
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
    assert service.world.enemy_triggered is True
    assert service.world.enemy_hp == 0
    assert service.world.enemy_visible is False
    assert service.world.loot_collected is True
    assert service.world.loot_visible is False
    assert service.world.danger_triggered is True
    assert service.world.danger is False
    assert service.world.player_x >= service.world.target_x - 72.0

    semantic_sequence = [
        action for action in service.world.semantic_actions
        if action in {"attack", "interact", "dodge"}
    ]
    assert semantic_sequence == ["attack", "interact", "dodge"]

    # Every loop re-entry must consume a new SceneState. Controller-side
    # prefetch is reused instead of forcing an otherwise redundant capture.
    frame_numbers = [int(item.split(":")[-1]) for item in service.world.scene_source_frame_ids]
    assert frame_numbers == sorted(frame_numbers)
    assert len(frame_numbers) == len(set(frame_numbers))
    prefetch_trace = {
        "attempts": service.world.prefetch_attempts,
        "successes": service.world.prefetch_successes,
        "consumed": service.world.prefetch_consumed,
        "controller_phases": service.world.provider_phases[-20:],
        "scene_source_frames": service.world.scene_source_frame_ids,
    }
    assert service.world.prefetch_successes >= 5, prefetch_trace
    assert service.world.prefetch_consumed >= 5, prefetch_trace

    semantic_result = dict(result.data_outputs["semantic"]["controller_result"])
    assert semantic_result["semantic_action"] == "dodge"
    assert semantic_result["terminal_scene_prefetch_attempt_count"] == 1
    assert semantic_result["terminal_scene_prefetch_success_count"] == 1
    continuous_result = dict(result.data_outputs["continuous"]["controller_result"])
    assert continuous_result["ok"] is True
    assert continuous_result["outcome"] == "success"
    assert continuous_result["input_clean"] is True

    input_runtime = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    assert input_runtime.get("input_clean") is True
    assert input_runtime.get("closed") is True
    assert input_runtime.get("held_keys") == []
    assert input_runtime.get("held_mouse_buttons") == []

    # Runner trace is intentionally compact and stores node outcomes rather than
    # duplicating full SceneState-source diagnostics on every loop.  The
    # deterministic provider records each SceneSource observation, while the
    # final SceneSource output proves that the strict re-entry admission stayed
    # active and accepted the latest transition.
    source_result = dict(result.data_outputs["scene_source"]["source_result"])
    source_diag = dict(source_result["diagnostics"])
    assert source_diag["require_strictly_newer_on_reentry"] is True
    assert source_diag["reentry_reference_present"] is True
    assert source_diag["reentry_recency"]["is_newer"] is True
    assert source_diag["reentry_recency"]["reference_identity"]["frame_id"] != source_diag["reentry_recency"]["candidate_identity"]["frame_id"]


def test_layer6o_scene_source_fails_closed_when_provider_replays_previous_observation_on_reentry() -> None:
    service = _Service(allow_prefetch=False, replay_same_on_second_source=True)
    outcome = service.run(_request("layer6o-stale-reentry-rejected"))
    result = outcome.result
    assert result is not None

    assert result.visited[-2:] == ["scene_source", "failed"]
    source_result = dict(result.data_outputs["scene_source"]["source_result"])
    assert source_result["ok"] is False
    assert source_result["detail"] == "SCENE_STATE_SOURCE_STRICTLY_NEWER_REENTRY_REQUIRED"
    recency = dict(source_result["diagnostics"]["reentry_recency"])
    assert recency["is_newer"] is False
    assert recency["reason"] in {"same_capture_observation", "same_observed_scene"}
    assert outcome.receipt.unique_runner is True
    assert outcome.receipt.second_runner is False
