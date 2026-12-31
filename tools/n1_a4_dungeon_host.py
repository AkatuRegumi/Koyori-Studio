"""Independent Windows trial window. Koyori observes only rendered pixels."""

from __future__ import annotations

import argparse
from datetime import datetime
from functools import partial
import math
import os
from pathlib import Path
import random
import shutil
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from tools.boss_trial_host import BossTrial, Skill
from tools.random_target_tracking_host import paint_player, planar_player_position, window_key, write_external_report


TITLE = "Koyori N-1 + A-4 Dungeon Trial"
SCROLLING_TITLE = "Koyori N-2 Scrolling Dungeon Trial"
CORRIDOR_TITLE = "Koyori N-4 Corridor Layout Trial"
LOOT_TITLE = "Koyori UX-1 Corridor Loot Trial"
SPATIAL_ROLES_TITLE = "Koyori N-2 Spatial Roles Trial"
SCENE_UNITS_TITLE = "Koyori Scene Units Dungeon Trial"
TACTICAL_TITLE = "Koyori Scene Units · 2.5D Trial"
WIDTH, HEIGHT = 720, 480
START, BOSS_ROOM = (2, 0), (0, 2)
ROOMS = {(2, 0), (2, 1), (1, 0), (1, 1), (0, 1), (0, 2)}
BLOCKED = {frozenset(((2, 1), (1, 1)))}
CORRIDOR_LAYOUTS = (
    ("layout_A", frozenset(ROOMS), frozenset(BLOCKED)),
    ("layout_B", frozenset(ROOMS - {(1, 0)}), frozenset()),
)
BADGE_OFFSET = 72
BOSS_HP = 240
SKILLS = {str(index): Skill(*values) for index, values in enumerate(
    [(20, 50, 20), (35, 120, 30), (50, 250, 40), (80, 600, 50), (110, 900, 50), (170, 1400, 50)], 1,
)}
DOORS = {
    "right": ((0, 1), (620, 260), (670, 260), (140, 285)),
    "left": ((0, -1), (100, 260), (50, 260), (580, 235)),
    "up": ((-1, 0), (360, 165), (360, 115), (390, 360)),
    "down": ((1, 0), (360, 385), (360, 435), (330, 175)),
}


class DungeonRound(BossTrial):
    width, height = WIDTH, HEIGHT
    rooms, blocked_edges = ROOMS, BLOCKED

    def __init__(self, *, seed, number, now):
        self.room = START
        self.room_history = [{"room": list(START), "at_ms": 0}]
        self.number = number
        speed = (210, 390)[(number - 1) % 2]
        super().__init__(seed=seed, boss_hp=BOSS_HP, speed=speed, skills=SKILLS, now=now)
        self.speed_y = (170, 310)[(number - 1) % 2]
        rng = random.Random(seed)
        self.spawn = (rng.uniform(125, 550), rng.uniform(160, 365))
        self.player_x, self.player_y = self.spawn
        self.path.clear()
        self._record_position(now)

    @property
    def in_range(self):
        return self.room == BOSS_ROOM

    def doorway_destination(self, direction):
        (dr, dc), _, _, _ = DOORS[direction]
        neighbor = self.room[0] + dr, self.room[1] + dc
        if neighbor in self.rooms and frozenset((self.room, neighbor)) not in self.blocked_edges:
            return neighbor
        return None

    def door_geometries(self):
        return DOORS

    def _move_player(self, now):
        super()._move_until(now)

    def _move_until(self, now):
        old_x, old_y = self.player_x, self.player_y
        self._move_player(now)
        self.player_y = max(BADGE_OFFSET + 14, self.player_y)
        if self.in_range:
            return
        dx, dy = self.player_x - old_x, self.player_y - old_y
        travel_squared = dx * dx + dy * dy
        for direction, (_, _, portal, spawn) in self.door_geometries().items():
            neighbor = self.doorway_destination(direction)
            if neighbor is None:
                continue
            along = ((portal[0] - old_x) * dx + (portal[1] - old_y) * dy) / travel_squared if travel_squared else 0
            along = min(1.0, max(0.0, along))
            if math.hypot(old_x + along * dx - portal[0], old_y + along * dy - portal[1]) <= 28:
                self.room = neighbor
                self.player_x, self.player_y = spawn
                self.room_history.append({"room": list(neighbor), "at_ms": self.elapsed(now), "door": direction})
                self._record_position(now)
                break

    def report(self):
        report = super().report()
        report.update(scenario="n1_a4_multiroom_trial", round=self.number, room_history=self.room_history,
                      goal_room=list(BOSS_ROOM), move_speed_y=self.speed_y)
        return report


class ScrollingDungeonRound(DungeonRound):
    width, height = 1440, 960
    occlusion_duration_ms = 220
    occlusion_range_px = 145
    obstruction = (1180, 548, 1220, 578)

    def __init__(self, *, seed, number, now):
        super().__init__(seed=seed, number=number, now=now)
        rng = random.Random(seed)
        self.spawn = (rng.uniform(690, 750), rng.uniform(550, 620))
        self.player_x, self.player_y = self.spawn
        self.path.clear()
        self._record_position(now)
        self.blackout_until = now
        self.transition_count = 0
        self.obstacle_bumps = 0
        self.occlusion_until = now
        self.occlusions = []

    def door_geometries(self):
        return self._scrolling_door_geometries(self.seed, 82, 70)

    def _scrolling_door_geometries(self, seed, offset_x, offset_y):
        rng = random.Random(seed * 11 + self.room[0] * 3 + self.room[1])
        x, y = 720 + rng.randint(-offset_x, offset_x), 520 + rng.randint(-offset_y, offset_y)
        return {
            "right": ((0, 1), (1305, y), (1335, y), (670, 565)),
            "left": ((0, -1), (135, y), (105, y), (775, 565)),
            "up": ((-1, 0), (x, 122), (x, 92), (710, 560)),
            "down": ((1, 0), (x, 840), (x, 870), (710, 540)),
        }

    def viewport_origin(self):
        return (
            round(min(self.width - WIDTH, max(0, self.player_x - WIDTH / 2))),
            round(min(self.height - HEIGHT, max(0, self.player_y - HEIGHT / 2))),
        )

    def obstacle(self):
        # Offset collision: a small side-step can clear the narrow obstruction.
        if self.room == (1, 0):
            return self.obstruction
        return None

    def _move_player(self, now):
        if now < self.blackout_until:
            self.last_time = now
            return
        x, y = planar_player_position(self, (now - max(self.last_time, self.blackout_until)) * self.movement_multiplier())
        self.last_time = now
        box = self.obstacle()
        if box and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            if (x, y) != (self.player_x, self.player_y):
                self.obstacle_bumps += 1
            return
        if (x, y) != (self.player_x, self.player_y):
            self.player_x, self.player_y = x, y
            self._record_position(now)

    def movement_multiplier(self):
        return 1.0

    def _move_until(self, now):
        old_room = self.room
        super()._move_until(now)
        if self.room != old_room:
            self.transition_count += 1
            self.blackout_until = now + (0.25, 0.35)[self.transition_count % 2]
        if self.room == (1, 1) and not self.occlusions:
            _, target, _, _ = self.door_geometries()["up"]
            if math.dist((self.player_x, self.player_y), target) < self.occlusion_range_px:
                self.occlusion_until = now + self.occlusion_duration_ms / 1000
                self.occlusions.append({
                    "room": list(self.room), "at_ms": self.elapsed(now), "duration_ms": self.occlusion_duration_ms,
                })

    def report(self):
        return dict(super().report(), scenario="n2_scrolling_dungeon_trial",
                    transitions=self.transition_count, obstacle_bumps=self.obstacle_bumps,
                    occlusions=self.occlusions)


class CorridorDungeonRound(ScrollingDungeonRound):
    """Ground truth for the two visible topologies and independent movement speeds."""

    def __init__(self, *, seed, number, now, heavy_alt=False, variable_doors=False):
        super().__init__(seed=seed, number=number, now=now)
        first_layout = random.Random(seed - number).randrange(len(CORRIDOR_LAYOUTS))
        self.layout_index = (first_layout + number - 1) % len(CORRIDOR_LAYOUTS)
        self.layout_label, self.rooms, self.blocked_edges = CORRIDOR_LAYOUTS[self.layout_index]
        self.role_slot = "heavy_alt" if heavy_alt else "scout"
        self.speed_x, self.speed_y = (165, 130) if heavy_alt else (390, 310)
        self.variable_doors = variable_doors

    def door_geometries(self):
        if self.variable_doors:
            return self._scrolling_door_geometries(self.seed, 190, 132)
        return self._scrolling_door_geometries(self.layout_index, 82, 70)

    def report(self):
        return dict(
            super().report(), scenario="n4_corridor_dungeon_trial",
            layout=self.layout_label, role_slot=self.role_slot, variable_doors=self.variable_doors,
        )


def corridor_skill_inventory():
    """Publish the authored skill fragments without the example's task selector."""
    from automation_studio.blueprint_v2 import load_blueprint_v2

    project = load_blueprint_v2(Path(__file__).resolve().parents[1] / "examples/ux1_corridor_loot_trial.blueprint_v2.json")
    remove = {"gather_enabled", "gather_loot"} | {
        f"{prefix}_{role}" for role in ("enemy", "loot")
        for prefix in ("scan", "condition", "known", "visible", "limit")
    }
    project.nodes = [node for node in project.nodes if node.id not in remove]
    project.edges = [edge for edge in project.edges if not remove.intersection((edge.src_node, edge.dst_node))]
    project.groups.clear()
    return project


def publish_trial_inventory(folder, window):
    from automation_studio.blueprint_v2 import save_blueprint_v2

    project = corridor_skill_inventory()
    binding, = (r.value for r in project.resources if r.resource_type == "window_binding")
    binding["process_executable"] = Path(sys.executable).name
    binding["title_match"]["value"] = window.windowTitle()
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples/n2_scrolling_targets", folder / "n2_scrolling_targets")
    save_blueprint_v2(project, folder / "inventory.blueprint_v2.json")
    write_external_report(folder / "ready.json", dict(pid=os.getpid(), hwnd=int(window.winId()), title=window.windowTitle()))


class CorridorLootDungeonRound(CorridorDungeonRound):
    """Independent clear, drop, and pickup rules for the authoring trial."""

    def __init__(self, *, seed, number, now, heavy_alt=False, variable_doors=False):
        super().__init__(seed=seed, number=number, now=now, heavy_alt=heavy_alt, variable_doors=variable_doors)
        self.boss_hp = self.max_hp = 60
        self.room_clears = []
        self.loot_pickups = []
        self.loot_collected = False
        self.loot_gathered = False

    @property
    def combat_center(self):
        return self.width // 2, 524

    @property
    def in_range(self):
        return self.room == BOSS_ROOM or math.dist((self.player_x, self.player_y), self.combat_center) <= 42

    @property
    def loot_point(self):
        if self.room not in {START, (1, 1)} or self.clear_at is None or self.loot_collected:
            return None
        x, y = self.combat_center
        return (x + 56, y + 28) if self.loot_gathered else (x + 120, y + 34)

    def doorway_destination(self, direction):
        if self.clear_at is None or self.loot_point is not None or self.room == BOSS_ROOM:
            return None
        return super().doorway_destination(direction)

    def _move_until(self, now):
        room, cleared = self.room, self.clear_at
        super()._move_until(now)
        if self.room != room:
            self.room_clears.append({"room": list(room), "cleared_at_ms": self.elapsed(cleared)})
            self.boss_hp = self.max_hp = BOSS_HP if self.room == BOSS_ROOM else 60
            self.clear_at = None
            self.loot_collected = False
            self.loot_gathered = False

    def key(self, key, down, now):
        super().key(key, down, now)
        if not down or self.loot_point is None:
            return
        if key == "g":
            self.loot_gathered = True
        elif key == "x" and math.dist((self.player_x, self.player_y), self.loot_point) <= 30:
            self.loot_collected = True
            self.loot_pickups.append({"room": list(self.room), "at_ms": self.elapsed(now)})

    def report(self):
        return dict(super().report(), scenario="ux1_corridor_loot_trial", room_clears=self.room_clears,
                    loot_pickups=self.loot_pickups, clear=self.room == BOSS_ROOM and self.clear_at is not None)


class SpatialRolesDungeonRound(ScrollingDungeonRound):
    occlusion_range_px = 88

    def __init__(self, *, seed, number, now):
        super().__init__(seed=seed, number=number, now=now)
        self.role_slot = "scout" if number % 2 else "vanguard"
        self.sprint_key = ""
        self.direction_pressed_at = {}
        self.tap_released_at = {}
        self.primed_room = None
        self.primed_at = now
        self.sprints = []
        if self.role_slot == "scout":
            self.speed_x, self.speed_y = 390, 310
        else:
            self.speed_x, self.speed_y = 150, 128
            self.skills.update({
                "1": Skill(120, 50, 20), "2": Skill(120, 120, 30), "3": Skill(120, 250, 40),
                "4": Skill(80, 600, 850), "5": Skill(110, 900, 950), "6": Skill(170, 1400, 1050),
            })

    def key(self, key, down, now):
        was_held = key in self.held
        super().key(key, down, now)
        if key not in ("w", "a", "s", "d"):
            return
        if not down:
            pressed_at = self.direction_pressed_at.pop(key, None)
            if was_held and pressed_at is not None and 0.16 <= now - pressed_at <= 0.31:
                self.tap_released_at[key] = now
            else:
                self.tap_released_at.pop(key, None)
            if key == self.sprint_key:
                self.sprint_key = ""
        elif not was_held:
            if self.primed_room != self.room:
                self.primed_room, self.primed_at = self.room, now
            self.direction_pressed_at[key] = now
            tap_at = self.tap_released_at.pop(key, float("-inf"))
            if self.role_slot == "vanguard" and 0.8 <= now - tap_at <= 1.15:
                self.sprint_key = key
                self.sprints.append({"key": key, "at_ms": self.elapsed(now)})

    def movement_multiplier(self):
        if self.sprint_key in self.held:
            return 2.9
        if self.role_slot == "vanguard" and self.last_time - self.primed_at < 1.2:
            return 0.2
        return 1.0

    def report(self):
        return dict(super().report(), scenario="n2_spatial_roles_trial",
                    role_slot=self.role_slot, sprints=self.sprints)


class SceneUnitsDungeonRound(SpatialRolesDungeonRound):
    def __init__(self, *, seed, number, now):
        self.room_clears = []
        super().__init__(seed=seed, number=number, now=now)
        self.boss_hp = self.max_hp = 60

    @property
    def combat_center(self):
        return (self.width // 2, 524) if self.room != BOSS_ROOM else (790, 480)

    @property
    def in_range(self):
        return math.dist((self.player_x, self.player_y), self.combat_center) <= 42

    def doorway_destination(self, direction):
        if self.clear_at is None or self.room == BOSS_ROOM:
            return None
        return super().doorway_destination(direction)

    def _move_until(self, now):
        old_room, clear_at = self.room, self.clear_at
        super()._move_until(now)
        if self.room != old_room:
            self.room_clears.append({"room": list(old_room), "cleared_at_ms": self.elapsed(clear_at)})
            self.boss_hp = self.max_hp = BOSS_HP if self.room == BOSS_ROOM else 60
            self.clear_at = None

    def report(self):
        return dict(super().report(), scenario="scene_units_dungeon_trial",
                    room_clears=list(self.room_clears), clear=self.room == BOSS_ROOM and self.clear_at is not None)


class TacticalDungeonRound(SceneUnitsDungeonRound):
    """Independent cast-time hit physics used by the existing Dungeon Host."""

    ROLE_ATTACKS = {
        "scout": {"6": (85, 208, Skill(240, 880, 70))},
        "vanguard": {"1": (0, 82, Skill(240, 260, 60))},
    }

    def __init__(self, *, seed, number, now, combat_only=False):
        self.facing_x = -1
        self._pending_casts = {}
        super().__init__(seed=seed, number=number, now=now)
        self.attack_bands = {key: (0, 210) for key in SKILLS}
        self.skills = {
            key: Skill(20, skill.cooldown_ms, 170)
            for key, skill in SKILLS.items()
        }
        for key, (minimum, maximum, skill) in self.ROLE_ATTACKS[self.role_slot].items():
            self.attack_bands[key] = (minimum, maximum)
            self.skills[key] = skill
        if combat_only:
            self.room = BOSS_ROOM
            self.room_history = [{"room": list(BOSS_ROOM), "at_ms": 0}]
            self.boss_hp = self.max_hp = BOSS_HP
            x, y = self.combat_center
            self.player_x, self.player_y = self.spawn = (x - 238, y + 84)
            self.path.clear()
            self._record_position(now)

    @property
    def combat_center(self):
        return (self.width // 2 + 115, 524) if self.room != BOSS_ROOM else super().combat_center

    def key(self, key, down, now):
        if down and key in {"a", "d"}:
            self.facing_x = 1 if key == "d" else -1
        super().key(key, down, now)

    def _can_cast(self):
        return self.clear_at is None

    def _cast_evidence(self, cast_id, key):
        target_x, target_y = self.combat_center
        dx, dy = target_x - self.player_x, target_y - self.player_y
        minimum, maximum = self.attack_bands[key]
        reason = ("facing" if self.facing_x * dx < 0 else "y_alignment" if abs(dy) > 28 else
                  "x_range" if not minimum <= abs(dx) <= maximum else "hit")
        self._pending_casts[cast_id] = (self.room, reason == "hit")
        return {"dx": round(dx, 3), "dy": round(dy, 3), "facing_x": self.facing_x, "hit_projection": reason,
                "min_dx": minimum, "max_dx": maximum, "max_abs_dy": 28, "room": list(self.room)}

    def _skill_hit(self, cast_id, key):
        room, hit = self._pending_casts.pop(cast_id)
        return room == self.room and hit

    def report(self):
        return dict(super().report(), scenario="scene_units_tactical_trial")


TARGET_RGB = (42, 194, 157)
ENEMY_RGB = (226, 116, 37)
BOSS_RGB = (164, 64, 242)
LOOT_RGB = (246, 215, 55)
MARK_STAMPS = {"up": (3, 3), "right": (12, 3), "down": (12, 12), "left": (3, 12)}
ROLE_COLORS = {"scout": (93, 159, 253), "vanguard": (252, 122, 68)}
ROLE_STAMPS = {"scout": (3, 3), "vanguard": (12, 12)}


def paint_marker(painter, x, y, color, stamp):
    painter.fillRect(x, y, 20, 20, QColor(*color))
    dx, dy = stamp
    painter.fillRect(x + dx, y + dy, 5, 5, QColor(247, 245, 208))
    painter.fillRect(x + 8, y + 8, 4, 4, QColor(28, 48, 63))


def paint_dungeon(painter, world):
    painter.fillRect(0, 0, WIDTH, HEIGHT, QColor("#192026"))
    scrolling = isinstance(world, ScrollingDungeonRound)
    spatial_roles = isinstance(world, SpatialRolesDungeonRound)
    loot_trial = isinstance(world, CorridorLootDungeonRound)
    scene_units = isinstance(world, (SceneUnitsDungeonRound, CorridorLootDungeonRound))
    view_x, view_y = world.viewport_origin() if scrolling else (0, 0)
    if scrolling and world.last_time < world.blackout_until:
        painter.fillRect(0, 0, WIDTH, HEIGHT, QColor("#0b0c0f"))
        return
    if scrolling:
        painter.setPen(QColor("#26313a"))
        for x in range(-view_x % 80, WIDTH, 80):
            painter.drawLine(x, 0, x, HEIGHT)
        for y in range(-view_y % 80, HEIGHT, 80):
            painter.drawLine(0, y, WIDTH, y)
        box = world.obstacle()
        if box:
            painter.fillRect(box[0] - view_x, box[1] - view_y, box[2] - box[0] + 1,
                             box[3] - box[1] + 1, QColor("#704733"))
        if isinstance(world, CorridorDungeonRound):
            painter.fillRect(830 - view_x, 410 - view_y, 10, 10, QColor("#F17B33"))
    boss_clear = world.room == BOSS_ROOM and world.clear_at is not None
    painter.fillRect(0, 0, 56, 48, QColor("#2dd95f" if boss_clear else "#303f50"))
    painter.setPen(QColor("#eef4fa"))
    painter.drawText(65, 26, f"第 {world.number} 局  ·  WASD / 1–6  ·  击杀后 F8 下一局")
    unit = "小怪" if scene_units and world.room != BOSS_ROOM else "Boss"
    painter.drawText(65, 49, f"{unit} HP {world.boss_hp}/{world.max_hp}  ·  移速 {world.speed_x:g}/{world.speed_y:g}")
    painter.drawText(18, 465, f"房间 {world.room[0] + 1},{world.room[1] + 1}  ·  CD 拒绝 {len(world.cooldown_violations)}")
    if spatial_roles:
        paint_marker(painter, 20, 64, ROLE_COLORS[world.role_slot], ROLE_STAMPS[world.role_slot])
        painter.drawText(50, 79, world.role_slot)
    markers = []
    for direction, (_, point, portal, _) in world.door_geometries().items():
        if scene_units and world.room != BOSS_ROOM and world.clear_at is None:
            if DungeonRound.doorway_destination(world, direction) is not None:
                painter.fillRect(portal[0] - view_x - 9, portal[1] - view_y - 9, 18, 18, QColor("#634f43"))
            continue
        if not world.in_range and world.doorway_destination(direction) is not None:
            if scrolling:
                if world.last_time >= world.occlusion_until or direction != "up":
                    markers.append((point[0] - view_x - 10, point[1] - view_y - 10, direction))
            else:
                painter.fillRect(point[0] - 10, point[1] - 10, 20, 20, QColor("#c09a42"))
            painter.fillRect(portal[0] - view_x - 9, portal[1] - view_y - 9, 18, 18, QColor("#dfba62"))
    for row in range(3):
        for col in range(3):
            cell = row, col
            x, y = 580 + col * 40, 12 + row * 40
            painter.fillRect(x, y, 40, 40, QColor("#466996" if cell in world.rooms else "#12161c"))
            if cell == BOSS_ROOM:
                painter.fillRect(x + 2, y + 2, 22, 22, QColor("#eb3737"))
            if cell == world.room:
                painter.fillRect(x + 14, y + 14, 24, 24, QColor("#00e5ff"))
    x, y = world.player_x - view_x, world.player_y - view_y
    paint_player(painter, x, y, world.half_player)
    if isinstance(world, TacticalDungeonRound):
        painter.setPen(QColor("#ffd277"))
        painter.drawLine(round(x), round(y), round(x) + 11 * world.facing_x, round(y))
    for marker_x, marker_y, direction in markers:
        paint_marker(painter, marker_x, marker_y, TARGET_RGB, MARK_STAMPS["up" if spatial_roles else direction])
    if spatial_roles and not world.in_range:
        paint_marker(painter, 52, 354, TARGET_RGB, MARK_STAMPS["up"])
    if scene_units and world.clear_at is None and (not loot_trial or world.room != BOSS_ROOM):
        cx, cy = world.combat_center
        rgb = BOSS_RGB if world.room == BOSS_ROOM else ENEMY_RGB
        painter.fillRect(cx - view_x - 10, cy - view_y - 10, 20, 20, QColor(*rgb))
    if loot_trial and world.loot_point is not None:
        lx, ly = world.loot_point
        painter.fillRect(lx - view_x - 7, ly - view_y - 7, 14, 14, QColor(*LOOT_RGB))
    compact_badge = spatial_roles or isinstance(world, CorridorDungeonRound)
    badge_half_width, badge_half_height = (4, 4) if compact_badge else (8, 7)
    # The tactical trial uses a full door template. Keep its player HUD to
    # the side so it cannot prolong the timed blackout during a vertical approach.
    badge_x = round(x) + (40 if isinstance(world, TacticalDungeonRound) else 0)
    painter.fillRect(badge_x - badge_half_width, round(y - BADGE_OFFSET) - badge_half_height,
                     2 * badge_half_width, 2 * badge_half_height, QColor("#eb28d2"))
    if world.in_range:
        painter.fillRect(360, 148, 420 - 20, 10, QColor("#303949"))
        painter.fillRect(360, 148, round(400 * world.boss_hp / world.max_hp), 10, QColor("#ef5263"))


class DungeonWindow(QWidget):
    def __init__(self, seed, report_dir, *, scrolling=False, spatial_roles=False, scene_units=False,
                 tactical=False, combat_only=False, corridor=False, heavy_alt=False, variable_doors=False,
                 loot_trial=False):
        super().__init__()
        self.seed = seed
        self.report_dir = report_dir
        self.last_reported_round = 0
        self.round_factory = (
            partial(TacticalDungeonRound, combat_only=combat_only) if tactical else
            partial(CorridorLootDungeonRound, heavy_alt=heavy_alt, variable_doors=variable_doors) if loot_trial else
            partial(CorridorDungeonRound, heavy_alt=heavy_alt, variable_doors=variable_doors) if corridor else
            SceneUnitsDungeonRound if scene_units else SpatialRolesDungeonRound if spatial_roles
            else ScrollingDungeonRound if scrolling else DungeonRound
        )
        self.world = self.round_factory(seed=seed, number=1, now=time.monotonic())
        self.setWindowTitle(TACTICAL_TITLE if tactical else LOOT_TITLE if loot_trial else CORRIDOR_TITLE if corridor else
                            SCENE_UNITS_TITLE if scene_units else SPATIAL_ROLES_TITLE if spatial_roles else
                            SCROLLING_TITLE if scrolling else TITLE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(WIDTH, HEIGHT)
        self.loot_keys = ("g", "x") if loot_trial else ()
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        scale = self.devicePixelRatioF()
        self.setFixedSize(math.ceil(WIDTH / scale), math.ceil(HEIGHT / scale))

    def tick(self):
        self.world.advance(time.monotonic())
        if (self.world.room == BOSS_ROOM and self.world.clear_at is not None and not self.world.held
                and self.last_reported_round != self.world.number):
            self._save_round()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        scale = self.devicePixelRatioF()
        painter.scale(1 / scale, 1 / scale)
        paint_dungeon(painter, self.world)
        painter.end()

    def keyPressEvent(self, event):
        key = "f8" if event.key() == Qt.Key.Key_F8 and not event.isAutoRepeat() else window_key(event)
        if key in ("w", "a", "s", "d", "f8", *SKILLS, *self.loot_keys):
            self.world.key(key, True, time.monotonic())

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_F8 and not event.isAutoRepeat():
            matched = "f8" in self.world.held
            self.world.key("f8", False, time.monotonic())
            if matched and self.world.room == BOSS_ROOM and self.world.clear_at is not None:
                self._save_round()
                self.world = self.round_factory(seed=self.world.seed + 1, number=self.world.number + 1, now=time.monotonic())
                self.update()
        else:
            key = window_key(event)
            if key in ("w", "a", "s", "d", *SKILLS, *self.loot_keys):
                self.world.key(key, False, time.monotonic())

    def focusOutEvent(self, event):
        self.world.focus_lost(time.monotonic())
        super().focusOutEvent(event)

    def _save_round(self):
        self.world.advance(time.monotonic())
        write_external_report(self.report_dir / f"round-{self.world.number:03}.json", self.world.report())
        self.last_reported_round = self.world.number

    def closeEvent(self, event):
        self._save_round()
        super().closeEvent(event)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=2831)
    parser.add_argument("--scrolling", action="store_true")
    parser.add_argument("--spatial-roles", action="store_true")
    parser.add_argument("--scene-units", action="store_true")
    parser.add_argument("--tactical", action="store_true")
    parser.add_argument("--corridor", action="store_true")
    parser.add_argument("--loot-trial", action="store_true")
    parser.add_argument("--home-session", type=Path)
    parser.add_argument("--heavy-alt", action="store_true")
    parser.add_argument("--variable-doors", action="store_true")
    parser.add_argument("--combat-only", action="store_true", help="在 2.5D 试验的首领房直接重复校准。")
    args = parser.parse_args(argv)
    if args.combat_only and not args.tactical:
        parser.error("--combat-only requires --tactical")
    if (args.heavy_alt or args.variable_doors) and not (args.corridor or args.loot_trial):
        parser.error("--heavy-alt and --variable-doors require --corridor or --loot-trial")
    reports = (
        "scene-units-tactical-windows-ground-truth" if args.tactical
        else "scene-units-windows-ground-truth" if args.scene_units
        else "n2-spatial-roles-windows-ground-truth" if args.spatial_roles
        else "n4-corridor-windows-ground-truth" if args.corridor
        else "ux1-corridor-loot-windows-ground-truth" if args.loot_trial
        else "n2-windows-ground-truth" if args.scrolling else "n1-a4-windows-ground-truth"
    )
    report_dir = Path("runs") / reports / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if args.home_session:
        if not args.loot_trial:
            parser.error("--home-session requires --loot-trial")
        report_dir = args.home_session
    report_dir.mkdir(parents=True)
    print(f"Ground Truth: {report_dir.resolve()}", flush=True)
    app = QApplication([])
    window = DungeonWindow(args.seed, report_dir, scrolling=args.scrolling, spatial_roles=args.spatial_roles,
                           scene_units=args.scene_units, tactical=args.tactical, combat_only=args.combat_only,
                           corridor=args.corridor, heavy_alt=args.heavy_alt, variable_doors=args.variable_doors,
                           loot_trial=args.loot_trial)
    if args.home_session:
        window.setWindowTitle(f"{LOOT_TITLE} · {report_dir.name}")
    window.show()
    if args.home_session:
        publish_trial_inventory(report_dir, window)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
