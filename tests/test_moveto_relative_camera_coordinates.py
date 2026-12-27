"""Phase 2B regression tests: follow-camera relative coordinates, wall-block jitter, world parity."""
from __future__ import annotations

import math
import time
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
)
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.intent_arbiter import scene_identity_from_scene_state
from automation_studio.semantic_action_executor import SemanticActionExecutor
from tests.test_continuous_move_to_2d import planar_plan
from tests.test_random_target_moveto_acceptance import (
    PaintedProduct,
    app,
    fixture_plan,
)
from tests.test_world_space_navigation import (
    execute as execute_world,
    setup as setup_world,
)
from tools.random_target_tracking_host import PlanarWorld


class FollowCameraPlanarWorld(PlanarWorld):
    """External world where screen camera follows the player (pins player sprite at screen center)."""

    def __init__(
        self,
        *,
        rel_x: float = 165.0,
        rel_y: float = -85.0,
        wall_blocked: bool = False,
        idle_jitter: bool = False,
        **kwargs,
    ):
        self.init_rel_x = float(rel_x)
        self.init_rel_y = float(rel_y)
        self.wall_blocked = bool(wall_blocked)
        self.idle_jitter = bool(idle_jitter)
        self.camera_step = 0
        self.world_player_x = 1200.0
        self.world_player_y = 900.0
        self.world_target_x = 1200.0 + self.init_rel_x
        self.world_target_y = 900.0 + self.init_rel_y
        super().__init__(rounds=1, width=900, height=420, scenario="static", **kwargs)

    def _sync_camera_to_screen(self):
        self.player_x = self.width / 2.0
        self.player_y = self.height * 0.55 if self.init_rel_y == 0.0 else self.height / 2.0
        self.target_x = self.player_x + (self.world_target_x - self.world_player_x)
        self.target_y = self.player_y + (self.world_target_y - self.world_player_y)

    def _new_target(self, now):
        self.world_player_x = 1200.0
        self.world_player_y = 900.0
        self.world_target_x = self.world_player_x + self.init_rel_x
        self.world_target_y = self.world_player_y + self.init_rel_y
        self._sync_camera_to_screen()
        self.current = dict(
            round=len(self.rounds) + 1,
            started_at=now,
            initial_distance=math.hypot(self.init_rel_x, self.init_rel_y),
            initial_offset=[self.init_rel_x, self.init_rel_y],
            collision=False,
            overshoot=False,
            key_downs=0,
            key_ups=0,
            direction_changes=0,
        )
        self.previous_direction = ""
        self.hit_time = None

    def advance(self, now):
        if self.last_time is None:
            self.last_time = now
        dt = max(0.0, min(0.1, now - self.last_time))
        self.last_time = now
        if self.finished or self.paused:
            return
        dx = int("d" in self.held) - int("a" in self.held)
        dy = int("s" in self.held) - int("w" in self.held)
        scale = math.sqrt(2.0) if dx and dy and self.normalize_diagonal else 1.0
        before = (
            self.world_target_x - self.world_player_x,
            self.world_target_y - self.world_player_y,
        )
        if not self.wall_blocked:
            self.world_player_x += dx * self.speed_x * dt / scale
            self.world_player_y += dy * self.speed_y * dt / scale
        self._sync_camera_to_screen()
        if self.idle_jitter:
            self.camera_step += 1
            # Tiny idle sprite pulse while blocked on a wall (< minimum_progress=1.0px).
            self.half_player = 18 + (2 if self.camera_step % 2 else 0)
            self.target_x += 0.25 if self.camera_step % 2 else -0.25
        after = (
            self.world_target_x - self.world_player_x,
            self.world_target_y - self.world_player_y,
        )
        if (dx and before[0] * after[0] < 0) or (dy and before[1] * after[1] < 0):
            self.current["overshoot"] = True
        distance = math.hypot(*after)
        if (
            not self.hidden_target
            and distance <= self.half_player + self.target_radius
            and self.hit_time is None
        ):
            self.hit_time = now
            self.current.update(
                collision=True, collision_at=now, collision_distance=distance
            )
        if self.hit_time is not None and not self.held and now - self.hit_time >= 1.1:
            self.rounds.append(dict(self.current))
            if len(self.rounds) >= self.round_limit:
                self.finished = True
            else:
                self._new_target(now)


@pytest.mark.parametrize("plane", ["xy", "horizontal"])
def test_follow_camera_pinned_player_converges_via_relative_vector(app, tmp_path, plane):
    if plane == "xy":
        path = planar_plan(tmp_path, rounds=1)
        world = FollowCameraPlanarWorld(rel_x=175.0, rel_y=-85.0)
    else:
        path = fixture_plan(tmp_path, 1)
        world = FollowCameraPlanarWorld(rel_x=-220.0, rel_y=0.0)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(max_ticks=64, max_duration_ms=15000, stop_radius=20.0)
    save_blueprint_v2(bp, path)

    service = PaintedProduct(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=5000,
                run_timeout_ms=30000,
                skip_wait=False,
                event_retention=12000,
            ),
            detailed_view_projection=False,
        )
    finally:
        world.advance(time.monotonic())
        service.capture_provider.close()

    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.unique_runner and not outcome.second_runner
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    assert ctrl["reason"] == "continuous_move_to_arrived"
    assert ctrl["atomic_action_count"] >= 1
    assert ctrl["min_distance_reached"] is not None
    assert ctrl["min_distance_reached"] <= 20.0
    assert ctrl["distance_reduced"] is not None and ctrl["distance_reduced"] > 120.0
    assert ctrl["progress_efficiency"] is not None and ctrl["progress_efficiency"] > 0.5
    assert world.current["collision"] is True
    assert not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True

    # Verify screen-space player stayed pinned while target scrolled relative to player,
    # and every frame exposed coherent scene["navigation"] relative vector fields.
    observed_pairs = [
        s
        for s in service.scenes
        if isinstance(s.get("player", {}).get("position"), dict)
        and isinstance(s.get("navigation", {}).get("target_position"), dict)
    ]
    assert len(observed_pairs) >= 2
    center_x = world.width / 2.0
    center_y = world.height * 0.55 if plane == "horizontal" else world.height / 2.0
    for s in observed_pairs:
        px = float(s["player"]["position"]["x"])
        py = float(s["player"]["position"]["y"])
        tx = float(s["navigation"]["target_position"]["x"])
        ty = float(s["navigation"]["target_position"]["y"])
        # Target circle can partially overlap the player square near arrival (shifting
        # detected blue centroid by a few px); player stays anchored near center throughout.
        assert abs(px - center_x) <= 5.0
        assert abs(py - center_y) <= 5.0
        nav = s["navigation"]
        assert abs(nav["delta_x"] - (tx - px)) <= 1e-6
        assert abs(nav["delta_y"] - (ty - py)) <= 1e-6
        assert abs(nav["relative_vector"]["x"] - (tx - px)) <= 1e-6
        assert abs(nav["relative_vector"]["y"] - (ty - py)) <= 1e-6
        assert abs(nav["distance"] - math.hypot(tx - px, ty - py)) <= 1e-6

    first_tx = float(observed_pairs[0]["navigation"]["target_position"]["x"])
    last_tx = float(observed_pairs[-1]["navigation"]["target_position"]["x"])
    assert abs(last_tx - first_tx) > 120.0


@pytest.mark.parametrize("identity_enabled", [False, True])
def test_wall_blocked_with_idle_sprite_jitter_stops_truthfully(app, tmp_path, identity_enabled):
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == "move")
    move.params.update(
        max_ticks=24,
        max_duration_ms=10000,
        minimum_progress=1.0,
        stuck_tick_limit=3,
        stop_radius=18.0,
    )
    temporal = next(r for r in bp.resources if r.resource_type == "temporal_scene_profile")
    temporal.value["identity_reacquisition"] = (
        {"enabled": True} if identity_enabled else {}
    )
    save_blueprint_v2(bp, path)

    world = FollowCameraPlanarWorld(
        rel_x=180.0, rel_y=-40.0, wall_blocked=True, idle_jitter=True
    )
    service = PaintedProduct(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                max_steps=3000,
                run_timeout_ms=15000,
                skip_wait=False,
            ),
            detailed_view_projection=False,
        )
    finally:
        world.advance(time.monotonic())
        service.capture_provider.close()

    assert not outcome.receipt.ok
    ctrl = outcome.result.data_outputs["move"]["controller_result"]
    if identity_enabled:
        assert ctrl["reason"] == "CONTINUOUS_MOVE_TO_VISUAL_MOTION_UNPROVEN"
        assert ctrl["visual_motion_records"][-1]["reason"] == "BBOX_DEFORMATION_ONLY"
    else:
        assert ctrl["reason"] == "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
        assert ctrl["stuck_ticks_total"] >= 3
    assert not world.current["collision"]
    assert not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True


def test_world_space_parity_and_alternate_verification_precheck(app, tmp_path):
    path, product, provider, world, _ = setup_world(tmp_path / "world_case", 0)
    out = execute_world(path, product, provider)
    assert out.receipt.ok, out.receipt.error
    ctrl = out.result.data_outputs["move"]["controller_result"]
    assert ctrl["reason"] == "continuous_move_to_arrived"
    assert ctrl["min_distance_reached"] is not None and ctrl["min_distance_reached"] <= 3.0
    assert ctrl["distance_reduced"] is not None and ctrl["distance_reduced"] > 40.0
    for s in product.scenes:
        assert s["coordinate_space"] == "world"
        px = s["player"]["position"]["x"]
        py = s["player"]["position"]["y"]
        tx = s["navigation"]["target_position"]["x"]
        ty = s["navigation"]["target_position"]["y"]
        assert abs(s["navigation"]["delta_x"] - (tx - px)) <= 1e-6
        assert abs(s["navigation"]["delta_y"] - (ty - py)) <= 1e-6
        assert abs(s["navigation"]["distance"] - math.hypot(tx - px, ty - py)) <= 1e-6

    # Alternate verification paths must still be observed before dispatching real input.
    scene = {
        "frame_id": "f1",
        "fresh": True,
        "observed_at_ms": 120,
        "expires_at_ms": 2000,
        "perception": {"frame_manifest": {"captured_at_monotonic": 0.12}},
        "navigation": {"relative_vector": {"x": 10.0, "y": 0.0}},
        "player": {},
    }
    dispatched = []

    class _RecordingSink:
        real_input = False

        def pulse(self, action, duration_ms):
            dispatched.append((action, duration_ms))
            return True

        def release_all(self, reason):
            return True

        def input_clean(self):
            return True

        def receipts(self):
            return []

    executor = SemanticActionExecutor(
        profile=default_wasd_game_control_profile(),
        input_sink=_RecordingSink(),
        scene_state_provider=lambda **_: scene,
        now_ms=lambda: 150,
    )
    receipt = executor(
        envelope={
            "dispatch_id": "alt-precheck-1",
            "goal_id": "g-alt-1",
            "intent_id": "i-alt-1",
            "binding_id": "b-alt-1",
            "executor_ref": "semantic-action",
            "task_type": "action",
            "executor_kind": "atomic_executor",
            "scene_identity": scene_identity_from_scene_state(scene),
            "payload": {
                "semantic_action": "move_right",
                "verification": {
                    "path": "navigation.relative_vector",
                    "operator": "changed",
                    "required_fresh": True,
                    "max_verify_attempts": 1,
                    "verify_interval_ms": 0,
                },
                "alternate_verifications": [
                    {
                        "path": "player.position",
                        "operator": "changed",
                        "required_fresh": True,
                    }
                ],
            },
        },
        node=SimpleNamespace(id="n1"),
        plan=SimpleNamespace(run_id="r-alt-1"),
        run_control=None,
    )
    assert receipt.status == "FAILED"
    assert receipt.detail == "SEMANTIC_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT"
    assert not dispatched
