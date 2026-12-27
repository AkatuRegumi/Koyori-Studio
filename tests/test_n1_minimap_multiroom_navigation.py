"""N-1 acceptance gates: memory-free multi-room dungeon navigation.

Isolated rendered-RGB fixtures + recording input only (never physical desktop
input or live WGC acceptance). Exercises the real saved Blueprint v2 ->
standard Compiler -> RuntimePlan -> unique Runner -> ClassicVisionProduct /
UnifiedPerceptionSceneSource / ContinuousMoveToControllerExecutor chain.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import math
from pathlib import Path
import time
from types import SimpleNamespace

import numpy as np
import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2Watcher,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
)
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import (
    _DeterministicApplicationService,
)
from automation_studio.game_control_profile import default_wasd_game_control_profile
from automation_studio.minimap_grid_navigation import (
    MINIMAP_GRID_RESOURCE_TYPE,
    MINIMAP_GRID_SCHEMA,
    MINIMAP_RESET_SPEC,
    MINIMAP_ROUTE_SPEC,
    classify_minimap_grid_on_frame,
    parse_minimap_grid_profile,
    plan_minimap_route,
)
from automation_studio.nodes.task_flow import WEIGHTED_ACTION_POOL_BEHAVIOR
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.window_service import RectInfo
from automation_studio.weighted_action_pool import POOL_SCHEMA, POOL_TYPE
from tests.test_a2_orchestrator_parameterized_strategy_selection import (
    _standard_opt_policy_params,
)
from tests.test_random_target_moveto_acceptance import RecordingInput

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "n1_minimap_multiroom_navigation",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

# ---------------------------------------------------------------------------
# Helpers: Synthetic Multi-Room 2D Dungeon Simulator (Rendered RGB Pixels)
# ---------------------------------------------------------------------------

DOOR_COORDS = {
    "right": (620.0, 260.0),
    "left": (100.0, 260.0),
    "up": (360.0, 165.0),
    "down": (360.0, 385.0),
}
PORTAL_COORDS = {
    "right": (670.0, 260.0),
    "left": (50.0, 260.0),
    "up": (360.0, 115.0),
    "down": (360.0, 435.0),
}
SPAWN_FROM_ENTRY = {
    "right": (140.0, 285.0),  # entered via right door -> spawned asymmetrically near left side
    "left": (580.0, 235.0),
    "up": (390.0, 360.0),
    "down": (330.0, 175.0),
}
MINIMAP_ROI = {"x": 580, "y": 12, "width": 120, "height": 120, "unit": "pixel", "coordinate_space": "window_client"}
PLAYER_BADGE_RGB = (235, 40, 210)  # overhead badge ONLY (feet are offset below!)
MINIMAP_PLAYER_RGB = (0, 229, 255)
MINIMAP_TARGET_RGB = (235, 55, 55)
MINIMAP_ROOM_RGB = (70, 105, 150)
MINIMAP_VOID_RGB = (18, 22, 28)
CLEAR_CUE_RGB = (45, 217, 95)  # #2DD95F


class MultiRoomDungeonWorld:
    """Isolated 2D multi-room dungeon rendered purely to RGB frames.

    Exposes ZERO memory coordinates to Koyori; the blueprint sees only rendered
    pixels (the player's overhead badge + the top-right minimap HUD).
    """

    title = "Koyori Multi-Room Trial"
    width = 720
    height = 480

    def __init__(
        self,
        *,
        rows: int = 3,
        cols: int = 3,
        rooms: set[tuple[int, int]],
        blocked_edges: set[tuple[tuple[int, int], tuple[int, int]]] | None = None,
        start_room: tuple[int, int] = (2, 0),
        boss_room: tuple[int, int] = (0, 2),
        start_pos: tuple[float, float] = (180.0, 320.0),
        speed_x: float = 280.0,
        speed_y: float = 220.0,
        overhead_offset_y: float = 72.0,
        auto_transition: bool = True,
        door_trigger_radius: float = 28.0,
    ) -> None:
        self.rows = rows
        self.cols = cols
        self.rooms = set(rooms)
        self.blocked_edges = set(blocked_edges or set())
        self.current_room = start_room
        self.boss_room = boss_room
        self.player_x, self.player_y = float(start_pos[0]), float(start_pos[1])
        self.speed_x = float(speed_x)
        self.speed_y = float(speed_y)
        self.overhead_offset_y = float(overhead_offset_y)
        self.auto_transition = bool(auto_transition)
        self.door_trigger_radius = float(door_trigger_radius)
        self.held: set[str] = set()
        self.last_time = time.monotonic()
        self.room_history: list[tuple[int, int]] = [start_room]
        self.boss_hp = 100
        self.boss_cleared = False
        self.skill_hits: list[str] = []

    def _edge_open(self, a: tuple[int, int], b: tuple[int, int]) -> bool:
        if b not in self.rooms:
            return False
        key = (a, b) if a <= b else (b, a)
        return key not in self.blocked_edges

    def _neighbor(self, room: tuple[int, int], direction: str) -> tuple[int, int]:
        dr, dc = {"right": (0, 1), "left": (0, -1), "up": (-1, 0), "down": (1, 0)}[direction]
        return (room[0] + dr, room[1] + dc)

    def advance(self, now: float) -> None:
        dt = max(0.0, float(now) - self.last_time)
        self.last_time = float(now)
        vx = (1.0 if "d" in self.held else 0.0) - (1.0 if "a" in self.held else 0.0)
        vy = (1.0 if "s" in self.held else 0.0) - (1.0 if "w" in self.held else 0.0)
        if vx and vy:
            inv = 1.0 / math.sqrt(2.0)
            vx *= inv
            vy *= inv
        self.player_x = max(36.0, min(self.width - 36.0, self.player_x + vx * self.speed_x * dt))
        self.player_y = max(
            self.overhead_offset_y + 12.0,
            min(self.height - 16.0, self.player_y + vy * self.speed_y * dt),
        )
        # Transition rooms when the character's aligned feet cross an open wall portal!
        if self.auto_transition and self.current_room != self.boss_room:
            for direction, (px, py) in PORTAL_COORDS.items():
                nxt = self._neighbor(self.current_room, direction)
                if self._edge_open(self.current_room, nxt):
                    if math.hypot(self.player_x - px, self.player_y - py) <= self.door_trigger_radius:
                        self.current_room = nxt
                        self.room_history.append(nxt)
                        self.player_x, self.player_y = SPAWN_FROM_ENTRY[direction]
                        break

    def key(self, key_name: str, down: bool, now: float) -> None:
        self.advance(now)
        k = str(key_name or "").lower()
        if down:
            self.held.add(k)
            if self.current_room == self.boss_room and k in {"1", "2", "3"} and not self.boss_cleared:
                self.skill_hits.append(k)
                self.boss_hp = max(0, self.boss_hp - 50)
                if self.boss_hp == 0:
                    self.boss_cleared = True
        else:
            self.held.discard(k)
            # Releasing movement keys at doorway threshold triggers transition cleanly
            self.advance(now)

    def render_rgb(self) -> np.ndarray:
        img = np.full((self.height, self.width, 3), (24, 30, 38), dtype=np.uint8)

        # Draw subtle floor markers for open doorways (never matching player badge color)
        for direction, (dx, dy) in DOOR_COORDS.items():
            nxt = self._neighbor(self.current_room, direction)
            if self._edge_open(self.current_room, nxt):
                ix, iy = int(round(dx)), int(round(dy))
                img[max(0, iy - 12):min(self.height, iy + 12), max(0, ix - 12):min(self.width, ix + 12)] = (95, 115, 80)

        # Draw ONLY the player's overhead badge (overhead_offset_y ABOVE true feet!)
        bx = int(round(self.player_x))
        by = int(round(self.player_y - self.overhead_offset_y))
        img[max(0, by - 9):min(self.height, by + 9), max(0, bx - 9):min(self.width, bx + 9)] = PLAYER_BADGE_RGB

        # Draw Boss CLEAR green indicator at (24, 24) when boss is cleared
        if self.boss_cleared:
            img[4:48, 4:52] = CLEAR_CUE_RGB

        # Draw top-right minimap grid HUD
        mx, my, mw, mh = MINIMAP_ROI["x"], MINIMAP_ROI["y"], MINIMAP_ROI["width"], MINIMAP_ROI["height"]
        img[my:my + mh, mx:mx + mw] = MINIMAP_VOID_RGB
        cw = mw // self.cols
        ch = mh // self.rows
        for r in range(self.rows):
            for c in range(self.cols):
                y0, y1 = my + r * ch + 3, my + (r + 1) * ch - 3
                x0, x1 = mx + c * cw + 3, mx + (c + 1) * cw - 3
                if (r, c) in self.rooms:
                    img[y0:y1, x0:x1] = MINIMAP_ROOM_RGB
                if (r, c) == self.boss_room:
                    img[y0 + 3:y1 - 3, x0 + 3:x1 - 3] = MINIMAP_TARGET_RGB
                if (r, c) == self.current_room:
                    # Bright cyan player marker inside cell center
                    img[y0 + 6:y1 - 6, x0 + 6:x1 - 6] = MINIMAP_PLAYER_RGB
        return img


class DungeonFrameProvider:
    provider_id = "isolated_dungeon_rgb"

    def __init__(self, world: MultiRoomDungeonWorld) -> None:
        self.world = world
        self.count = 0
        self.closed = False

    def is_available(self) -> bool:
        return not self.closed

    def capture_frame(self, *, region=None, frame_id: int = 1):
        self.count += 1
        self.world.advance(time.monotonic())
        rgb = self.world.render_rgb()
        frame = FrameSnapshot(
            width=self.world.width,
            height=self.world.height,
            pixel_format="RGB",
            data=rgb.tobytes(),
            bytes_per_line=self.world.width * 3,
            frame_id=frame_id,
            source=self.provider_id,
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=region or (0, 0, self.world.width, self.world.height),
            captured_at_monotonic=time.monotonic(),
            metadata={"backend_generation": 1, "device_generation": 1},
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")

    def close(self, *args, **kwargs) -> None:
        self.closed = True


class DungeonRecordingInput(RecordingInput):
    def _deliver_recorded(self, r):
        if r.action == "key_press":
            self.requests.append(r)
            dur = max(0.01, float(getattr(r, "duration", 0.0) or 0.0))
            self.world.key(r.key, True, time.monotonic())
            end = time.monotonic() + dur
            while True:
                now = time.monotonic()
                self.world.advance(now)
                if now >= end:
                    break
                time.sleep(min(0.015, end - now))
            self.world.key(r.key, False, time.monotonic())
            from automation_studio.services.input_service import InputResult
            return InputResult(
                ok=True, action=r.action, backend=r.backend, key=r.key, hwnd=r.hwnd,
                dry_run=False, requires_foreground=True, foreground_activated=True,
                safety_confirmed=True, real_input_enabled=True,
                resolved_window={"hwnd": r.hwnd},
                metadata={"isolated_recording_transport": True},
            )
        return super()._deliver_recorded(r)


class DungeonAppService(_DeterministicApplicationService):
    def __init__(self, world: MultiRoomDungeonWorld) -> None:
        super().__init__()
        self.world = world
        self.capture_provider = DungeonFrameProvider(world)
        rect = RectInfo(100, 100, 100 + world.width, 100 + world.height)
        self.window_service.info = replace(
            self.window_service.info,
            title=world.title,
            process_executable="python.exe",
            hwnd=7788,
            rect=rect,
            client_rect=rect,
        )
        self.input_service = DungeonRecordingInput(world)
        self.scenes: list[dict] = []
        self.set_scene_state_projection_observer_factory(
            lambda _: lambda s: self.scenes.append(dict(s))
        )

    def _build_application_services(self, request):
        return RuntimeServiceBundle(
            capture_window_service=self.window_service,
            input_window_service=self.window_service,
            mss_capture_provider=self.capture_provider,
            input_service=self.input_service,
            input_sleep_fn=time.sleep,
            input_now_ms=lambda: int(time.time() * 1000),
        )


def _minimap_profile_value(
    *,
    rows: int = 3,
    cols: int = 3,
    blocked_edges: list | None = None,
    explicit_edges: list | None = None,
    goal_mode: str = "target_marker",
    fixed_target_cell: list[int] | None = None,
    fallback_explore_unvisited: bool = False,
) -> dict:
    return {
        "schema_version": MINIMAP_GRID_SCHEMA,
        "rows": rows,
        "cols": cols,
        "roi": dict(MINIMAP_ROI),
        "cell_inset_ratio": 0.15,
        "player_markers": [{"color": "#00E5FF", "tolerance": 24, "min_ratio": 0.05}],
        "target_markers": [{"color": "#EB3737", "tolerance": 24, "min_ratio": 0.05}],
        "room_markers": [{"color": "#466996", "tolerance": 24, "min_ratio": 0.05}],
        "explicit_edges": list(explicit_edges or []),
        "blocked_edges": list(blocked_edges or []),
        "goal_mode": goal_mode,
        "fixed_target_cell": fixed_target_cell,
        "fallback_explore_unvisited": fallback_explore_unvisited,
        "door_targets_by_direction": {
            d: {"x": xy[0], "y": xy[1], "coordinate_space": "window_client"}
            for d, xy in DOOR_COORDS.items()
        },
        "door_target_max_age_ms": 10000,
    }


def _build_multiroom_navigation_blueprint(
    path: Path,
    *,
    overhead_offset_y: float = 72.0,
    blocked_edges: list | None = None,
    layout_variants: list | None = None,
    max_rooms: int = 12,
    single_step_only: bool = False,
    with_boss_combat: bool = False,
) -> Path:
    from automation_studio.formal_resource_authoring import default_formal_resource_value

    temporal_val = default_formal_resource_value("temporal_scene_profile", "nav_temporal")
    temporal_val.update(enabled=True, loss_tolerance_frames=0, reset_on_source_identity_change=True)
    resources = [
        BlueprintV2Resource(
            id="win",
            resource_type="window_binding",
            name="DungeonWindow",
            value={
                "schema": "window_binding_resource_v0_1",
                "binding_id": "window_binding:dungeon",
                "title_match": {"mode": "exact", "value": MultiRoomDungeonWorld.title},
                "process_executable": "python.exe",
                "selected_window_role": "primary",
                "ambiguity_policy": "fail_closed",
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="cap",
            resource_type="capture_source",
            name="DungeonCapture",
            value={
                "schema": "capture_source_resource_v0_1",
                "source_id": "capture_source:dungeon",
                "source_kind": "window_client",
                "coordinate_space": "window_client",
                "provider_id": "mss_window_client",
                "source": "mss_window_client",
                "window_binding_id": "window_binding:dungeon",
                "roi": {"unit": "normalized", "x": 0, "y": 0, "width": 1, "height": 1},
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="cap_transport",
            resource_type="capture_transport",
            name="DungeonCaptureTransport",
            value={
                "schema": "capture_transport_resource_v0_1",
                "transport_id": "capture_transport:dungeon",
                "provider_id": "mss_window_client",
                "enabled": True,
                "fallback_policy": "none",
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="temporal",
            resource_type="temporal_scene_profile",
            name="NavTemporal",
            value=temporal_val,
        ),
        BlueprintV2Resource(
            id="controls",
            resource_type="game_control_profile",
            name="WASD",
            value=default_wasd_game_control_profile().to_dict(),
        ),
        BlueprintV2Resource(
            id="policy",
            resource_type="supervised_desktop_io_policy",
            name="DungeonPolicy",
            value={
                "schema": "supervised_desktop_io_policy_resource_v0_1",
                "policy_id": "dungeon_nav_policy",
                "mode": "supervised_broad_desktop_real",
                "capture_scope": "window",
                "window_binding_id": "window_binding:dungeon",
                "monitor_index": 0,
                "allowed_actions": ["key_down", "key_up", "key_press"],
                "allowed_coordinate_spaces": ["window_client", "screen"],
                "max_actions": 4000,
                "max_total_duration_ms": 120000,
                "max_target_age_ms": 10000,
                "require_fresh_action_target": True,
                "require_operator_presence": True,
                "require_emergency_stop": True,
                "allow_human_takeover": True,
                "resource_revision": "rev-0001",
                "max_actions_per_second": 64,
                "max_action_burst": 64,
            },
        ),
        BlueprintV2Resource(
            id="output",
            resource_type="output_transport",
            name="DungeonOutput",
            value={
                "schema": "output_transport_resource_v0_1",
                "transport_id": "output_transport:dungeon",
                "backend_id": "bound_foreground_pyautogui",
                "enabled": True,
                "fallback_policy": "none",
                "settings": {
                    "foreground_activation_mode": "if_needed",
                    "foreground_settle_ms": 0,
                    "post_action_pause_ms": 0,
                },
                "resource_revision": "rev-0001",
            },
        ),
        BlueprintV2Resource(
            id="minimap_cfg",
            resource_type=MINIMAP_GRID_RESOURCE_TYPE,
            name="DungeonMinimap",
            value={
                **_minimap_profile_value(blocked_edges=blocked_edges),
                "layout_variants": list(layout_variants or []),
            },
        ),
    ]

    perception_profile = {
        "schema_version": "unified_perception_profile_v0_2",
        "profile_id": "player_overhead_foot_projection",
        "coordinate_space": "window_client",
        "frame_max_age_ms": 1000,
        "event_ttl_ms": 1000,
        "state_ttl_ms": 1000,
        "target_loss_tolerance_frames": 0,
        "observers": [
            {
                "observer_id": "player_overhead_badge",
                "observer_type": "rgb_color_region",
                "enabled": True,
                "params": {
                    "target_rgb": list(PLAYER_BADGE_RGB),
                    "tolerance": 22,
                    "min_pixels": 40,
                    "multi_instance": True,
                    "component_min_pixels": 40,
                },
                "output": {
                    "kind": "entity_position",
                    "entity_role": "player",
                    "entity_id": "player",
                    "scene_path": "",
                    "present_value": True,
                    "measurement_unit": "ratio",
                    # Overhead badge -> true character foot projection!
                    "position_anchor": "center",
                    "position_offset_x": 0.0,
                    "position_offset_y": float(overhead_offset_y),
                },
            }
        ],
    }

    nodes = [
        BlueprintV2Node("start", "core.start", "Start"),
        BlueprintV2Node(
            "nav_gate",
            "orchestrator.bounded_cycle_gate",
            "Room Step Budget",
            params={
                "max_elapsed_ms": 60000,
                "max_cycles": max_rooms,
                "max_dispatches": max_rooms,
                "complete_on_dispatch_budget": False,
            },
        ),
        BlueprintV2Node("route", MINIMAP_ROUTE_SPEC, "Minimap Grid Route"),
        BlueprintV2Node(
            "observe",
            "orchestrator.scene_state_source",
            "Observe Player Feet",
            params={
                "perception_profile": perception_profile,
                "required_fresh": True,
                "require_strictly_newer_on_reentry": False,
            },
        ),
        BlueprintV2Node(
            "move",
            "controller.continuous_move_to_task",
            "Move Feet To Doorway",
            params={
                "controller_kind": "continuous_move_to",
                "target_mode": "spatial_action_target",
                "movement_plane": "xy",
                "player_path": "player.position.x",
                "player_y_path": "player.position.y",
                "require_entity_evidence": True,
                "require_scene_context": False,
                "stop_radius": 22.0,
                "axis_deadzone": 10.0,
                "max_ticks": 96,
                "max_duration_ms": 15000,
                "pulse_ms": 55,
                "arrival_confirmation_frames": 1,
                "minimum_progress": 0.5,
                "stuck_tick_limit": 6,
                "max_direction_changes": 24,
            },
        ),
        BlueprintV2Node("done", "core.log", "Arrived", params={"message": "N-1 navigation complete"}),
        BlueprintV2Node("failed", "core.fail", "Failed", params={"reason": "N1_NAVIGATION_FAILED"}),
        BlueprintV2Node("res_win", "resource.window_binding", "Win", params={"resource_id": "win"}),
        BlueprintV2Node("res_cap", "resource.capture_source", "Cap", params={"resource_id": "cap"}),
        BlueprintV2Node("res_ct", "resource.capture_transport", "CapT", params={"resource_id": "cap_transport"}),
        BlueprintV2Node("res_temp", "resource.temporal_scene_profile", "Temp", params={"resource_id": "temporal"}),
        BlueprintV2Node("res_ctrl", "resource.game_control_profile", "Ctrl", params={"resource_id": "controls"}),
        BlueprintV2Node("res_pol", "resource.supervised_desktop_io_policy", "Pol", params={"resource_id": "policy"}),
        BlueprintV2Node("res_out", "resource.output_transport", "Out", params={"resource_id": "output"}),
        BlueprintV2Node("res_mm", "resource.minimap_grid_profile", "Minimap", params={"resource_id": "minimap_cfg"}),
    ]

    edges = [
        BlueprintV2Edge("e_start", "exec", "start", "success", "nav_gate", "exec_in"),
        BlueprintV2Edge("e_gate_cont", "exec", "nav_gate", "continue", "route", "exec_in"),
        BlueprintV2Edge("e_gate_done", "exec", "nav_gate", "completed", "failed", "exec_in"),
        BlueprintV2Edge("e_route_move", "exec", "route", "route_ready", "observe", "exec_in"),
        BlueprintV2Edge("e_route_fail", "exec", "route", "failure", "failed", "exec_in"),
        BlueprintV2Edge("e_obs_move", "exec", "observe", "success", "move", "exec_in"),
        BlueprintV2Edge("e_obs_fail", "exec", "observe", "failure", "failed", "exec_in"),
        BlueprintV2Edge(
            "e_move_next",
            "exec",
            "move",
            "success",
            "done" if single_step_only else "cmp_right",
            "exec_in",
        ),
        BlueprintV2Edge("e_move_fail", "exec", "move", "failure", "failed", "exec_in"),
        BlueprintV2Edge("e_move_to", "exec", "move", "timeout", "failed", "exec_in"),
        BlueprintV2Edge("d_door", "data", "route", "door_target", "move", "action_target"),
        BlueprintV2Edge("r_mm_route", "resource", "res_mm", MINIMAP_GRID_RESOURCE_TYPE, "route", MINIMAP_GRID_RESOURCE_TYPE),
        BlueprintV2Edge("r_cap_route", "resource", "res_cap", "capture_source", "route", "capture_source"),
        BlueprintV2Edge("r_cap_obs", "resource", "res_cap", "capture_source", "observe", "capture_source"),
        BlueprintV2Edge("r_ct_obs", "resource", "res_ct", "capture_transport", "observe", "capture_transport"),
        BlueprintV2Edge("r_temp_obs", "resource", "res_temp", "temporal_scene_profile", "observe", "temporal_scene_profile"),
        BlueprintV2Edge("r_ctrl_move", "resource", "res_ctrl", "game_control_profile", "move", "game_control_profile"),
        BlueprintV2Edge("r_pol_move", "resource", "res_pol", "supervised_desktop_io_policy", "move", "supervised_desktop_io_policy"),
        BlueprintV2Edge("r_out_move", "resource", "res_out", "output_transport", "move", "output_transport"),
        BlueprintV2Edge("r_win_move", "resource", "res_win", "window_binding", "move", "window_binding"),
    ]

    if not single_step_only:
        step_dirs = [("right", "d"), ("left", "a"), ("up", "w"), ("down", "s")]
        for idx, (dname, key_name) in enumerate(step_dirs):
            cmp_id = f"cmp_{dname}"
            br_id = f"br_{dname}"
            step_id = f"step_{dname}"
            nodes.extend([
                BlueprintV2Node(
                    cmp_id,
                    "logic.compare",
                    f"Dir == {dname}",
                    params={"operator": "==", "right": dname, "value_type": "string"},
                ),
                BlueprintV2Node(br_id, "logic.branch", f"Is {dname}"),
                BlueprintV2Node(
                    step_id,
                    "input.key_press",
                    f"Cross {dname} Door",
                    params={"key": key_name, "duration": 0.34},
                ),
            ])
            next_cmp = f"cmp_{step_dirs[idx + 1][0]}" if idx + 1 < len(step_dirs) else "failed"
            edges.extend([
                BlueprintV2Edge(f"d_{cmp_id}", "data", "route", "next_direction", cmp_id, "left_value"),
                BlueprintV2Edge(f"e_{cmp_id}_br", "exec", cmp_id, "success", br_id, "exec_in"),
                BlueprintV2Edge(f"d_{cmp_id}_br", "data", cmp_id, "result", br_id, "condition"),
                BlueprintV2Edge(f"e_{br_id}_ok", "exec", br_id, "true", step_id, "exec_in"),
                BlueprintV2Edge(f"e_{br_id}_no", "exec", br_id, "false", next_cmp, "exec_in"),
                BlueprintV2Edge(f"e_{step_id}_ok", "exec", step_id, "success", "nav_gate", "exec_in"),
                BlueprintV2Edge(f"r_pol_{step_id}", "resource", "res_pol", "supervised_desktop_io_policy", step_id, "supervised_desktop_io_policy"),
                BlueprintV2Edge(f"r_out_{step_id}", "resource", "res_out", "output_transport", step_id, "output_transport"),
            ])

    watchers: list[BlueprintV2Watcher] = []
    settings: dict = {
        "dry_run": False,
        "real_input": True,
        "real_perception": True,
        "supervised_broad_desktop": True,
        "run_timeout_ms": 60000,
        "max_steps": 2000,
    }

    if with_boss_combat:
        pool_actions = [
            {"action_id": "s1", "name": "Burst 1", "enabled": True, "weight": 100.0, "key": "1", "semantic_action": "", "cooldown_ms": 40, "hold_ms": 10, "wait_ms": 20},
            {"action_id": "s2", "name": "Burst 2", "enabled": True, "weight": 50.0, "key": "2", "semantic_action": "", "cooldown_ms": 40, "hold_ms": 10, "wait_ms": 20},
        ]
        resources.append(
            BlueprintV2Resource(
                id="boss_skills",
                resource_type=POOL_TYPE,
                name="BossSkills",
                value={"schema_version": POOL_SCHEMA, "actions": pool_actions},
            )
        )
        nodes.extend([
            BlueprintV2Node("enter_combat", "state.set", "Enter Combat", params={"state_id": "combat", "scope": "combat"}),
            BlueprintV2Node("combat_goal", "task.goal", "Boss Goal", params={"goal_name": "Boss", "intent_kind": "combat"}),
            BlueprintV2Node(
                "combat_module",
                "task.module_reference",
                "Boss Pool",
                params={
                    "module_id": "combat",
                    "module_kind": "combat",
                    "intent_kind": "combat",
                    "behavior": WEIGHTED_ACTION_POOL_BEHAVIOR,
                    "idle_poll_ms": 30,
                    "reset_pool_on_stage_cycle": True,
                    "dry_run_only": False,
                },
            ),
            BlueprintV2Node(
                "combat_invoke",
                "task.capability_invocation",
                "Invoke Boss Pool",
                params={
                    "execute": True,
                    "dispatch_by_binding_kind": True,
                    "runner_managed_inflight": True,
                    "default_execution_mode": "continuous",
                    "allow_real_input": True,
                },
            ),
            BlueprintV2Node("watch_clear", "watcher.color_match", "Watch Clear", params={"coordinate_space": "window_client"}),
            BlueprintV2Node(
                "watch_clear_pts",
                "resource.color_point_set",
                "Clear Point",
                params={"space": "window_client", "points": [{"x": 24, "y": 24, "color": "#2DD95F", "tolerance": 12}]},
            ),
            BlueprintV2Node(
                "gate_clear",
                "task.default_handoff",
                "Clear Handoff",
                params={"trigger_mode": "watcher"},
            ),
            BlueprintV2Node("ret_clear", "task.default_return", "End Combat", params={"resume_default": False}),
            BlueprintV2Node("reset_mm", MINIMAP_RESET_SPEC, "Reset Minimap"),
            BlueprintV2Node("res_skills", "resource.weighted_action_pool", "Skills", params={"resource_id": "boss_skills"}),
        ])
        edges.extend([
            BlueprintV2Edge("e_arrived_combat", "exec", "route", "arrived", "enter_combat", "exec_in"),
            BlueprintV2Edge("ec1", "exec", "enter_combat", "success", "combat_goal", "exec_in"),
            BlueprintV2Edge("ec2", "exec", "combat_goal", "success", "combat_module", "exec_in"),
            BlueprintV2Edge("ec3", "exec", "combat_module", "success", "combat_invoke", "exec_in"),
            BlueprintV2Edge("ec4", "exec", "combat_invoke", "dispatched", "gate_clear", "exec_in"),
            BlueprintV2Edge("ec5", "exec", "gate_clear", "released", "ret_clear", "exec_in"),
            BlueprintV2Edge("ec6", "exec", "ret_clear", "finished", "reset_mm", "exec_in"),
            BlueprintV2Edge("ec7", "exec", "reset_mm", "success", "done", "exec_in"),
            BlueprintV2Edge("dc_goal", "data", "combat_goal", "active_goal", "combat_invoke", "active_goal"),
            BlueprintV2Edge("dc_mod", "resource", "combat_module", "module_reference", "combat_invoke", "executor_bindings"),
            BlueprintV2Edge("dc_inf", "data", "combat_invoke", "inflight_task", "gate_clear", "default_dispatch"),
            BlueprintV2Edge("dc_ho", "data", "gate_clear", "handoff", "ret_clear", "handoff"),
            BlueprintV2Edge("rc_ctrl", "resource", "res_ctrl", "game_control_profile", "combat_invoke", "game_control_profile"),
            BlueprintV2Edge("rc_pol", "resource", "res_pol", "supervised_desktop_io_policy", "combat_invoke", "supervised_desktop_io_policy"),
            BlueprintV2Edge("rc_out", "resource", "res_out", "output_transport", "combat_invoke", "output_transport"),
            BlueprintV2Edge("rc_pool", "resource", "res_skills", POOL_TYPE, "combat_module", POOL_TYPE),
            BlueprintV2Edge("rc_wcap", "resource", "res_cap", "capture_source", "watch_clear", "capture_source"),
            BlueprintV2Edge("rc_wpts", "resource", "watch_clear_pts", "color_points", "watch_clear", "color_points"),
            BlueprintV2Edge("rc_rst_mm", "resource", "res_mm", MINIMAP_GRID_RESOURCE_TYPE, "reset_mm", MINIMAP_GRID_RESOURCE_TYPE),
        ])
        watchers.append(
            BlueprintV2Watcher(
                id="w_clear",
                name="Boss Clear",
                watch_node="watch_clear",
                action="handoff",
                target_node="gate_clear",
                scope="combat",
                priority=50,
                interval_ms=50,
                cooldown_ms=60,
                stable_hits=1,
                rearm_on_disappear=True,
            )
        )
        settings["global_watcher_scheduler_enabled"] = True
        settings["state_machine"] = {
            "initial_state": "travel",
            "default_scope": "travel",
            "scopes": [
                {"id": "travel", "enabled": True},
                {"id": "combat", "enabled": True},
            ],
        }
    else:
        edges.append(BlueprintV2Edge("e_route_arrived", "exec", "route", "arrived", "done", "exec_in"))

    project = BlueprintV2Project(
        name="N1 Multi-Room Dungeon Navigation",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        resources=resources,
        watchers=watchers,
        settings=settings,
    )
    save_blueprint_v2(project, path)
    return path


# ---------------------------------------------------------------------------
# Gate N1-G1: Minimap Grid Classifier, BFS Topology & Fail-Closed Guards
# ---------------------------------------------------------------------------


def test_n1_g1_minimap_grid_classifier_bfs_topology_and_fail_closed():
    """Proves pure minimap grid classification, wall/decoy-aware BFS routing,
    unvisited exploration backtracking, and strict fail-closed error handling.
    """
    rooms = {(2, 0), (2, 1), (1, 0), (1, 1), (0, 1), (0, 2)}
    blocked = {((1, 1), (2, 1))}
    world = MultiRoomDungeonWorld(
        rooms=rooms,
        blocked_edges=blocked,
        start_room=(2, 0),
        boss_room=(0, 2),
    )
    profile = parse_minimap_grid_profile(_minimap_profile_value(blocked_edges=[[[2, 1], [1, 1]]]))

    rgb = world.render_rgb()
    frame = FrameSnapshot(
        width=world.width,
        height=world.height,
        pixel_format="RGB",
        data=rgb.tobytes(),
        bytes_per_line=world.width * 3,
        frame_id=1,
        coordinate_space="window_client",
        region=(0, 0, world.width, world.height),
        captured_at_monotonic=time.monotonic(),
    )
    observed = classify_minimap_grid_on_frame(frame, profile)
    assert observed["player_cells"] == [[2, 0]]
    assert observed["target_cells"] == [[0, 2]]
    assert len(observed["occupied_cells"]) == 6

    # BFS MUST go UP to (1,0), NOT RIGHT into walled-off decoy (2,1)!
    route = plan_minimap_route(observed, profile, previous_cell=None, visited_cells=set())
    assert route["ok"] and route["status"] == "route_ready"
    assert route["next_direction"] == "up"
    assert route["planned_path"] == [[2, 0], [1, 0], [1, 1], [0, 1], [0, 2]]
    assert route["remaining_hops"] == 4
    assert route["room_changed"] is False

    # Move player to (1,0) -> confirms room_changed=True and next_direction="right"
    world.current_room = (1, 0)
    frame2 = FrameSnapshot(
        width=world.width, height=world.height, pixel_format="RGB",
        data=world.render_rgb().tobytes(), bytes_per_line=world.width * 3,
        frame_id=2, coordinate_space="window_client",
        region=(0, 0, world.width, world.height), captured_at_monotonic=time.monotonic(),
    )
    route2 = plan_minimap_route(
        classify_minimap_grid_on_frame(frame2, profile),
        profile,
        previous_cell=(2, 0),
        visited_cells={(2, 0)},
    )
    assert route2["ok"] and route2["room_changed"] is True
    assert route2["next_direction"] == "right" and route2["remaining_hops"] == 3

    # Explore-unvisited mode routes to nearest unvisited room & arrives when all visited
    explore_profile = parse_minimap_grid_profile(
        _minimap_profile_value(blocked_edges=[[[2, 1], [1, 1]]], goal_mode="explore_unvisited")
    )
    exp = plan_minimap_route(observed, explore_profile, previous_cell=None, visited_cells={(2, 0)})
    assert exp["ok"] and exp["status"] == "route_ready" and exp["next_direction"] == "right"
    exp_done = plan_minimap_route(observed, explore_profile, previous_cell=(1, 0), visited_cells=rooms)
    assert exp_done["ok"] and exp_done["status"] == "arrived" and exp_done["at_target"] is True

    # Fail-closed: missing player marker
    missing_obs = {**observed, "player_cells": []}
    r_miss = plan_minimap_route(missing_obs, profile)
    assert not r_miss["ok"] and r_miss["status"] == "player_missing" and r_miss["next_direction"] == "none"

    # Fail-closed: ambiguous duplicate player marker
    amb_obs = {**observed, "player_cells": [[2, 0], [1, 0]]}
    r_amb = plan_minimap_route(amb_obs, profile)
    assert not r_amb["ok"] and r_amb["status"] == "player_ambiguous"

    # Fail-closed: target walled off -> unreachable
    walled_profile = parse_minimap_grid_profile(
        _minimap_profile_value(blocked_edges=[[[0, 1], [0, 2]]])
    )
    r_unreach = plan_minimap_route(observed, walled_profile)
    assert not r_unreach["ok"] and r_unreach["status"] == "unreachable"


def test_minimap_blocked_target_explores_reachable_rooms_toward_marker():
    observed = {
        "player_cells": [[3, 1]],
        "target_cells": [[0, 3]],
        "occupied_cells": [[3, 0], [3, 1], [2, 1], [2, 2], [2, 3], [1, 2], [0, 2], [0, 3]],
    }
    profile = parse_minimap_grid_profile(_minimap_profile_value(
        rows=4, cols=4, blocked_edges=[[[0, 2], [1, 2]]], fallback_explore_unvisited=True,
    ))

    explore = plan_minimap_route(observed, profile)
    assert explore["ok"] and explore["status"] == "route_ready" and not explore["at_target"]
    # The closest candidate (0, 2) is blocked and (1, 2) wins the tie with (2, 3).
    assert explore["planned_path"] == [[3, 1], [2, 1], [2, 2], [1, 2]]
    assert explore["next_direction"] == "up"

    revealed = {**observed, "player_cells": [[1, 2]],
                "occupied_cells": [*observed["occupied_cells"], [1, 3]]}
    direct = plan_minimap_route(revealed, profile, visited_cells={(3, 1), (2, 1), (2, 2)})
    assert direct["planned_path"] == [[1, 2], [1, 3], [0, 3]]
    assert direct["next_direction"] == "right"

    for options, visited in (
        ({**profile, "fallback_explore_unvisited": False}, set()),
        (profile, {(3, 0), (2, 1), (2, 2), (2, 3), (1, 2)}),
    ):
        unreachable = plan_minimap_route(observed, options, visited_cells=visited)
        assert not unreachable["ok"] and unreachable["detail"] == "MINIMAP_ROUTE_UNREACHABLE"
        assert unreachable["target_cell"] == [0, 3]
        assert unreachable["next_direction"] == "none"


def test_minimap_layout_variants_read_pixels_and_select_their_own_edges():
    first = {(2, 0), (2, 1), (1, 0), (1, 1), (0, 1), (0, 2)}
    second = first - {(1, 0)}
    definitions = [
        {
            "occupied_cells": sorted(first),
            "target_cell": [0, 2],
            "blocked_edges": [[[2, 0], [2, 1]]],
        },
        {
            "occupied_cells": sorted(second),
            "target_cell": [0, 2],
            "explicit_edges": [
                [[2, 0], [2, 1]], [[2, 1], [1, 1]],
                [[1, 1], [0, 1]], [[0, 1], [0, 2]],
            ],
        },
    ]
    profile = parse_minimap_grid_profile({**_minimap_profile_value(), "layout_variants": definitions})
    assert parse_minimap_grid_profile(profile) == profile

    def route(rooms, player_cell, previous_layout_id=""):
        world = MultiRoomDungeonWorld(rooms=rooms, start_room=player_cell)
        frame = FrameSnapshot(
            width=world.width,
            height=world.height,
            pixel_format="RGB",
            data=world.render_rgb().tobytes(),
            bytes_per_line=world.width * 3,
            frame_id=1,
            coordinate_space="window_client",
            region=(0, 0, world.width, world.height),
            captured_at_monotonic=time.monotonic(),
        )
        return plan_minimap_route(
            classify_minimap_grid_on_frame(frame, profile), profile, previous_layout_id=previous_layout_id
        )

    route_a = route(first, (2, 0))
    route_b = route(second, (2, 0))
    assert route_a["next_direction"] == "up"
    assert route_b["next_direction"] == "right"
    assert route_a["layout_id"] == profile["layout_variants"][0]["layout_id"]
    assert route_b["layout_id"] == profile["layout_variants"][1]["layout_id"]
    assert route_a["layout_id"] != route_b["layout_id"]
    assert route(first, (1, 0))["layout_id"] == route_a["layout_id"]
    assert route(first, (0, 2))["layout_id"] == route_a["layout_id"]
    assert route(first | {(0, 0)}, (2, 0))["status"] == "layout_unmatched"
    changed = route(second, (2, 0), previous_layout_id=route_a["layout_id"])
    assert changed["status"] == "layout_changed"
    assert not changed["ok"] and changed["next_cell"] is None

    with pytest.raises(ValueError, match="MINIMAP_LAYOUT_VARIANTS_VISUALLY_AMBIGUOUS"):
        parse_minimap_grid_profile({
            **_minimap_profile_value(),
            "layout_variants": [definitions[0], {**definitions[0], "blocked_edges": []}],
        })


# ---------------------------------------------------------------------------
# Gate N1-G2: Overhead-to-Foot Projection + 2D action_target MoveTo (2 Speeds)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "start_pos,speeds",
    [
        ((130.0, 380.0), (180.0, 140.0)),  # Slow character, bottom-left spawn
        ((520.0, 150.0), (420.0, 320.0)),  # Fast character, top-right spawn
    ],
    ids=["slow_char_bottom_left", "fast_char_top_right"],
)
def test_n1_g2_overhead_foot_anchor_2d_action_target_moveto_two_speeds(tmp_path, start_pos, speeds):
    """Proves a single saved Blueprint v2 aligns the character's TRUE FEET
    (projected +80px below an overhead visual badge) to the minimap-selected
    2D doorway action_target across two very different character speeds & spawns.
    """
    bp_path = _build_multiroom_navigation_blueprint(
        tmp_path / "n1_g2_single_door.blueprint_v2.json",
        overhead_offset_y=80.0,
        single_step_only=True,
    )
    world = MultiRoomDungeonWorld(
        rooms={(1, 0), (1, 1)},
        start_room=(1, 0),
        boss_room=(1, 1),  # next_direction == "right" -> doorway (640, 260)
        start_pos=start_pos,
        speed_x=speeds[0],
        speed_y=speeds[1],
        overhead_offset_y=80.0,
        auto_transition=False,  # measure exact final foot alignment at door!
    )
    service = DungeonAppService(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=bp_path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                emergency_stop_armed=True,
                human_takeover_priority=True,
                run_timeout_ms=30000,
            ),
            detailed_view_projection=False,
        )
        world.advance(time.monotonic())
    finally:
        service.capture_provider.close()

    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]

    # Verify true FEET landed inside doorway stop_radius (head is 80px higher!)
    door_x, door_y = DOOR_COORDS["right"]
    foot_dist = math.hypot(world.player_x - door_x, world.player_y - door_y)
    head_dist = math.hypot(world.player_x - door_x, (world.player_y - 80.0) - door_y)
    assert foot_dist <= 24.0, f"feet missed door: feet=({world.player_x:.1f},{world.player_y:.1f}) dist={foot_dist:.1f}"
    assert head_dist >= 55.0  # confirms overhead badge was projected to feet, not walked head-first!

    route_out = outcome.result.data_outputs["route"]
    assert route_out["next_direction"] == "right"
    assert route_out["door_target"]["metadata"]["target_reference_kind"] == "spatial"


# ---------------------------------------------------------------------------
# Gate N1-G3: End-to-End Branching Multi-Room Dungeon (2 Characters, Zero Memory)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "char_label,start_pos,speeds,alternate_layout",
    [
        ("slow_alt", (150.0, 350.0), (210.0, 170.0), False),
        ("fast_main", (510.0, 210.0), (390.0, 310.0), True),
    ],
)
def test_n1_g3_multiroom_branching_dungeon_traversal_two_characters_no_memory(
    tmp_path, char_label, start_pos, speeds, alternate_layout
):
    """Compile the same saved layout list and traverse two visually distinct maps."""
    rooms_a = {(2, 0), (2, 1), (1, 0), (1, 1), (0, 1), (0, 2)}
    rooms_b = rooms_a - {(1, 0)}
    variants = [
        {"occupied_cells": sorted(rooms_a), "target_cell": [0, 2], "blocked_edges": [[[2, 1], [1, 1]]]},
        {"occupied_cells": sorted(rooms_b), "target_cell": [0, 2]},
    ]
    bp_path = _build_multiroom_navigation_blueprint(
        tmp_path / f"n1_g3_{char_label}.blueprint_v2.json",
        overhead_offset_y=72.0,
        layout_variants=variants,
        max_rooms=10,
        single_step_only=False,
    )
    world = MultiRoomDungeonWorld(
        rooms=rooms_b if alternate_layout else rooms_a,
        blocked_edges=set() if alternate_layout else {((1, 1), (2, 1))},
        start_room=(2, 0),
        boss_room=(0, 2),
        start_pos=start_pos,
        speed_x=speeds[0],
        speed_y=speeds[1],
        overhead_offset_y=72.0,
        auto_transition=True,
    )
    service = DungeonAppService(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=bp_path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                emergency_stop_armed=True,
                human_takeover_priority=True,
                run_timeout_ms=45000,
            ),
            detailed_view_projection=False,
        )
        world.advance(time.monotonic())
    finally:
        service.capture_provider.close()

    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    first_hop = (2, 1) if alternate_layout else (1, 0)
    assert world.room_history == [(2, 0), first_hop, (1, 1), (0, 1), (0, 2)]
    assert outcome.result.data_outputs["route"]["at_target"] is True
    assert outcome.result.data_outputs["route"]["current_cell_id"] == "r0_c2"
    assert outcome.result.data_outputs["route"]["room_changed"] is True
    layout_id = outcome.result.data_outputs["route"]["layout_id"]
    parsed = parse_minimap_grid_profile({**_minimap_profile_value(), "layout_variants": variants})
    assert layout_id == parsed["layout_variants"][int(alternate_layout)]["layout_id"]
    assert outcome.result.recognition_results["route"]["facts"]["layout_id"] == layout_id


# ---------------------------------------------------------------------------
# Gate N1-G4: N-1 Multi-Room Navigation -> A-4 Boss Combat + Minimap Reset
# ---------------------------------------------------------------------------


def test_n1_g4_minimap_arrival_into_a4_boss_combat_and_route_state_reset(tmp_path):
    """Proves N-1 multi-room traversal hands off seamlessly on `arrived` into
    A-4 WeightedActionPool combat, clears the Boss via real rendered pixels,
    and resets run-scoped minimap state cleanly via logic.reset_minimap_route_state.
    """
    bp_path = _build_multiroom_navigation_blueprint(
        tmp_path / "n1_g4_nav_plus_combat.blueprint_v2.json",
        overhead_offset_y=72.0,
        max_rooms=6,
        with_boss_combat=True,
    )
    world = MultiRoomDungeonWorld(
        rooms={(1, 0), (1, 1), (0, 1)},
        start_room=(1, 0),
        boss_room=(0, 1),
        start_pos=(180.0, 280.0),
        speed_x=340.0,
        speed_y=260.0,
        overhead_offset_y=72.0,
        auto_transition=True,
    )
    service = DungeonAppService(world)
    try:
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=bp_path,
                execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
                operator_confirmed_real_input=True,
                emergency_stop_armed=True,
                human_takeover_priority=True,
                run_timeout_ms=45000,
            ),
            detailed_view_projection=False,
        )
        world.advance(time.monotonic())
    finally:
        service.capture_provider.close()

    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert not world.held
    assert world.room_history == [(1, 0), (1, 1), (0, 1)]
    assert world.boss_cleared is True and len(world.skill_hits) >= 2
    assert "reset_mm" in outcome.result.visited
    assert outcome.result.data_outputs["reset_mm"]["reset"] is True
