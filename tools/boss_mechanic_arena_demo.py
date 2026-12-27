"""Open-source 2D Boss Mechanic Arena Demo & Pure-Pixel Canonical Runner Showcase.

100% original geometric vector art (zero third-party/copyrighted game assets).
Demonstrates Koyori observing ONLY rendered RGB pixels, running a compiled
Saved Blueprint v2 (``target.hazard_evasion_from_scene_state``) through the
Unique Runner to:
  1. Walk out of single & overlapping double Red Circle AoE hazards (WASD).
  2. Jump over full-arena Gold Shockwave telegraphs (Space).
  3. Attack the Boss during safe windows (J).

Modes:
  --mode demo        Live visible Qt window driven by Koyori's Unique Runner
  --mode interactive Play manually with WASD + Space + J
  --mode headless    Offscreen deterministic verification returning JSON scorecard
"""
from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import random
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QBrush
from PySide6.QtWidgets import QApplication, QWidget

from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.input_backend_registry import (
    InputBackendDescriptor,
    default_input_backend_descriptor_registry,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.semantic_navigation_target import build_boss_mechanic_avoidance_blueprint
from automation_studio.services.input_service import InputBackend, InputRequest, InputResult, InputService

ARENA_W = 960
ARENA_H = 640
PLAY_RECT = {"x": 44, "y": 72, "width": 872, "height": 524}


@dataclass
class RedCircleHazard:
    hazard_id: str
    x: float
    y: float
    radius: float
    total_s: float = 1.35
    remaining_s: float = 1.35
    detonated: bool = False


@dataclass
class ShockwaveTelegraph:
    wave_id: str
    warn_s: float = 0.56
    remaining_s: float = 0.56
    triggered: bool = False


@dataclass
class BossArenaState:
    seed: int = 20261226
    sim_time_s: float = 0.0
    player_x: float = 300.0
    player_y: float = 340.0
    player_radius: float = 16.0
    player_speed: float = 330.0
    jump_remaining_s: float = 0.0
    jump_cooldown_s: float = 0.0
    attack_flash_s: float = 0.0
    attack_cooldown_s: float = 0.0
    hurt_flash_s: float = 0.0
    boss_x: float = 690.0
    boss_y: float = 340.0
    boss_hp: int = 300
    boss_max_hp: int = 300
    hazards: list[RedCircleHazard] = field(default_factory=list)
    shockwave: ShockwaveTelegraph | None = None
    next_mechanic_s: float = 0.65
    mechanic_index: int = 0
    held_keys: set[str] = field(default_factory=set)
    # Scorecard metrics (oracle-only, NEVER exposed to Koyori's perception!)
    red_circles_spawned: int = 0
    red_circles_dodged: int = 0
    shockwaves_spawned: int = 0
    shockwaves_jumped: int = 0
    hits_taken: int = 0
    boss_damage_dealt: int = 0
    actions_received: int = 0
    last_overlay_target: tuple[float, float] | None = None
    last_overlay_decision: str = ""
    _rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    @property
    def airborne(self) -> bool:
        return self.jump_remaining_s > 0.0

    def press_key_down(self, key: str) -> None:
        k = key.strip().lower()
        self.actions_received += 1
        if k in {"w", "a", "s", "d", "up", "down", "left", "right"}:
            mapped = {"up": "w", "down": "s", "left": "a", "right": "d"}.get(k, k)
            self.held_keys.add(mapped)
        elif k == "space" and self.jump_cooldown_s <= 0.0:
            self.jump_remaining_s = 0.68
            self.jump_cooldown_s = 0.72
        elif k == "j" and self.attack_cooldown_s <= 0.0:
            self.attack_flash_s = 0.14
            self.attack_cooldown_s = 0.32
            if self.boss_hp > 0:
                dmg = 10
                self.boss_hp = max(0, self.boss_hp - dmg)
                self.boss_damage_dealt += dmg

    def press_key_up(self, key: str) -> None:
        k = key.strip().lower()
        mapped = {"up": "w", "down": "s", "left": "a", "right": "d"}.get(k, k)
        self.held_keys.discard(mapped)

    def step(self, dt: float) -> None:
        dt = max(0.0, min(float(dt), 0.1))
        self.sim_time_s += dt
        if self.jump_remaining_s > 0.0:
            self.jump_remaining_s = max(0.0, self.jump_remaining_s - dt)
        if self.jump_cooldown_s > 0.0:
            self.jump_cooldown_s = max(0.0, self.jump_cooldown_s - dt)
        if self.attack_flash_s > 0.0:
            self.attack_flash_s = max(0.0, self.attack_flash_s - dt)
        if self.attack_cooldown_s > 0.0:
            self.attack_cooldown_s = max(0.0, self.attack_cooldown_s - dt)
        if self.hurt_flash_s > 0.0:
            self.hurt_flash_s = max(0.0, self.hurt_flash_s - dt)

        # Player WASD movement
        vx = (1.0 if "d" in self.held_keys else 0.0) - (1.0 if "a" in self.held_keys else 0.0)
        vy = (1.0 if "s" in self.held_keys else 0.0) - (1.0 if "w" in self.held_keys else 0.0)
        if vx != 0.0 or vy != 0.0:
            norm = math.hypot(vx, vy)
            self.player_x += (vx / norm) * self.player_speed * dt
            self.player_y += (vy / norm) * self.player_speed * dt
            self.player_x = max(PLAY_RECT["x"] + 22.0, min(PLAY_RECT["x"] + PLAY_RECT["width"] - 22.0, self.player_x))
            self.player_y = max(PLAY_RECT["y"] + 22.0, min(PLAY_RECT["y"] + PLAY_RECT["height"] - 22.0, self.player_y))

        # Boss gentle vertical hover
        self.boss_y = 334.0 + math.sin(self.sim_time_s * 1.4) * 70.0

        # Spawn Boss mechanics on a realistic cadence: Red Circle -> Double Red Circle -> Gold Shockwave -> repeat
        if self.sim_time_s >= self.next_mechanic_s and not self.hazards and self.shockwave is None:
            pattern = self.mechanic_index % 3
            self.mechanic_index += 1
            if pattern == 0:
                self._spawn_red_circle(self.player_x, self.player_y, radius=74.0, duration=1.35)
                self.next_mechanic_s = self.sim_time_s + 2.05
            elif pattern == 1:
                # Overlapping double red circle so blind single-axis movement could fail!
                self._spawn_red_circle(self.player_x, self.player_y, radius=70.0, duration=1.45)
                offset_x = 95.0 if self.player_x < 500.0 else -95.0
                offset_y = self._rng.choice((-45.0, 45.0))
                self._spawn_red_circle(
                    max(PLAY_RECT["x"] + 90.0, min(PLAY_RECT["x"] + PLAY_RECT["width"] - 90.0, self.player_x + offset_x)),
                    max(PLAY_RECT["y"] + 90.0, min(PLAY_RECT["y"] + PLAY_RECT["height"] - 90.0, self.player_y + offset_y)),
                    radius=68.0,
                    duration=1.45,
                )
                self.next_mechanic_s = self.sim_time_s + 2.25
            else:
                self.shockwaves_spawned += 1
                self.shockwave = ShockwaveTelegraph(wave_id=f"wave_{self.shockwaves_spawned}", warn_s=0.56, remaining_s=0.56)
                self.next_mechanic_s = self.sim_time_s + 1.85

        # Update Red Circle hazards
        surviving: list[RedCircleHazard] = []
        for hz in self.hazards:
            hz.remaining_s -= dt
            if hz.remaining_s <= 0.0:
                dist = math.hypot(self.player_x - hz.x, self.player_y - hz.y)
                if dist < hz.radius + self.player_radius * 0.35:
                    self.hits_taken += 1
                    self.hurt_flash_s = 0.32
                else:
                    self.red_circles_dodged += 1
            else:
                surviving.append(hz)
        self.hazards = surviving

        # Update Shockwave telegraph
        if self.shockwave is not None:
            self.shockwave.remaining_s -= dt
            if self.shockwave.remaining_s <= 0.0:
                if self.airborne:
                    self.shockwaves_jumped += 1
                else:
                    self.hits_taken += 1
                    self.hurt_flash_s = 0.32
                self.shockwave = None

    def _spawn_red_circle(self, x: float, y: float, *, radius: float, duration: float) -> None:
        self.red_circles_spawned += 1
        self.hazards.append(RedCircleHazard(
            hazard_id=f"red_{self.red_circles_spawned}",
            x=float(x), y=float(y), radius=float(radius),
            total_s=float(duration), remaining_s=float(duration),
        ))

    def scorecard(self) -> dict[str, Any]:
        return {
            "sim_time_s": round(self.sim_time_s, 2),
            "red_circles_spawned": self.red_circles_spawned,
            "red_circles_dodged": self.red_circles_dodged,
            "shockwaves_spawned": self.shockwaves_spawned,
            "shockwaves_jumped": self.shockwaves_jumped,
            "hits_taken": self.hits_taken,
            "boss_damage_dealt": self.boss_damage_dealt,
            "boss_hp_remaining": self.boss_hp,
            "actions_received": self.actions_received,
            "held_keys_at_end": sorted(self.held_keys),
        }


def render_arena_image(state: BossArenaState, *, show_overlay: bool = True) -> QImage:
    """Render clean vector frame into an RGB888 QImage (zero third-party assets)."""
    img = QImage(ARENA_W, ARENA_H, QImage.Format.Format_RGB888)
    img.fill(QColor(13, 18, 28))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Playable arena grid
    arena_rect = QRectF(PLAY_RECT["x"], PLAY_RECT["y"], PLAY_RECT["width"], PLAY_RECT["height"])
    p.setPen(QPen(QColor(34, 48, 70), 2))
    p.setBrush(QBrush(QColor(16, 23, 35)))
    p.drawRoundedRect(arena_rect, 10, 10)
    p.setPen(QPen(QColor(24, 34, 52), 1))
    for gx in range(PLAY_RECT["x"] + 64, PLAY_RECT["x"] + PLAY_RECT["width"], 64):
        p.drawLine(gx, PLAY_RECT["y"], gx, PLAY_RECT["y"] + PLAY_RECT["height"])
    for gy in range(PLAY_RECT["y"] + 64, PLAY_RECT["y"] + PLAY_RECT["height"], 64):
        p.drawLine(PLAY_RECT["x"], gy, PLAY_RECT["x"] + PLAY_RECT["width"], gy)

    # Shockwave gold telegraph banner (pure pixel signal: R>230, G>180, B<40 in top banner y=12..46)
    if state.shockwave is not None:
        prog = 1.0 - max(0.0, state.shockwave.remaining_s / max(0.01, state.shockwave.warn_s))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 196, 12)))
        p.drawRoundedRect(QRectF(260, 14, 440, 34), 8, 8)
        p.setPen(QColor(18, 18, 24))
        p.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        p.drawText(QRectF(260, 14, 440, 34), Qt.AlignmentFlag.AlignCenter,
                   f"SHOCKWAVE TELEGRAPH · JUMP (SPACE)! {state.shockwave.remaining_s:.2f}s")
        # Visual expanding gold floor ring around Boss
        ring_r = 40.0 + prog * 460.0
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(245, 185, 35), 4))
        p.drawEllipse(QPointF(state.boss_x, state.boss_y), ring_r, ring_r)
    else:
        p.setPen(QColor(180, 198, 224))
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        hud = (
            f"KOYORI BOSS MECHANIC ARENA  |  "
            f"Red Dodged: {state.red_circles_dodged}/{state.red_circles_spawned}  |  "
            f"Shockwave Jumped: {state.shockwaves_jumped}/{state.shockwaves_spawned}  |  "
            f"Hits: {state.hits_taken}  |  Boss HP: {state.boss_hp}/{state.boss_max_hp}"
        )
        p.drawText(QRectF(44, 16, 872, 34), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, hud)

    # Red Circle AoE Hazards (bright crimson fill+ring: R>220, G<45, B<55)
    for hz in state.hazards:
        prog = 1.0 - max(0.0, hz.remaining_s / max(0.01, hz.total_s))
        p.setPen(QPen(QColor(255, 34, 42), 4))
        p.setBrush(QBrush(QColor(232, 30, 38)))
        p.drawEllipse(QPointF(hz.x, hz.y), hz.radius, hz.radius)
        # Inner expanding countdown ring (still bright crimson-red)
        inner_r = max(6.0, hz.radius * prog)
        p.setPen(QPen(QColor(255, 120, 120), 2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(hz.x, hz.y), inner_r, inner_r)

    # Boss (magenta core: R>210, G<45, B>210)
    p.setPen(QPen(QColor(255, 110, 255), 3))
    p.setBrush(QBrush(QColor(225, 36, 232)))
    p.drawEllipse(QPointF(state.boss_x, state.boss_y), 32.0, 32.0)
    # Boss HP bar above Boss
    bar_w = 88.0
    hp_ratio = max(0.0, state.boss_hp / max(1, state.boss_max_hp))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(QColor(40, 48, 64)))
    p.drawRect(QRectF(state.boss_x - bar_w / 2, state.boss_y - 48, bar_w, 7))
    p.setBrush(QBrush(QColor(180, 90, 240)))
    p.drawRect(QRectF(state.boss_x - bar_w / 2, state.boss_y - 48, bar_w * hp_ratio, 7))

    # Attack beam flash (non-cyan pale violet so it doesn't confuse player centroid!)
    if state.attack_flash_s > 0.0:
        p.setPen(QPen(QColor(175, 165, 255), 4))
        p.drawLine(QPointF(state.player_x, state.player_y), QPointF(state.boss_x, state.boss_y))

    # Optional visual overlay showing Koyori's chosen escape target (subtle gray-green, doesn't trigger red/cyan/gold detectors!)
    if show_overlay and state.last_overlay_target is not None:
        tx, ty = state.last_overlay_target
        p.setPen(QPen(QColor(72, 180, 115), 2, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(state.player_x, state.player_y), QPointF(tx, ty))
        p.drawEllipse(QPointF(tx, ty), 8.0, 8.0)
    if show_overlay and state.last_overlay_decision:
        p.setPen(QColor(130, 215, 165))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(
            QRectF(52, PLAY_RECT["y"] + PLAY_RECT["height"] + 6, 860, 24),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            f"Unique Runner · Pure-Pixel Decision: {state.last_overlay_decision}",
        )

    # Player (bright cyan core: R<30, G>220, B>235; airborne lifts visually with shadow)
    lift = 16.0 if state.airborne else 0.0
    if state.airborne:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(40, 55, 75)))
        p.drawEllipse(QPointF(state.player_x, state.player_y + 6.0), 14.0, 6.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(120, 200, 160), 3))
        p.drawEllipse(QPointF(state.player_x, state.player_y - lift), 24.0, 24.0)
    p.setPen(QPen(QColor(255, 255, 255) if state.hurt_flash_s > 0.0 else QColor(120, 248, 255), 3))
    p.setBrush(QBrush(QColor(10, 236, 250)))
    p.drawEllipse(QPointF(state.player_x, state.player_y - lift), state.player_radius, state.player_radius)

    p.end()
    return img


def extract_boss_arena_scene_from_rgb(
    rgb: np.ndarray, *, frame_id: int, observed_at_ms: int,
) -> dict[str, Any]:
    """Pure-pixel Observer: builds a fresh SceneState reading ONLY RGB pixels (zero oracle access)."""
    h, w, _ = rgb.shape
    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]

    entities: list[dict[str, Any]] = []

    # 1. Player core detection (cyan: R<40, G>210, B>230)
    py_idx, px_idx = np.where((r < 40) & (g > 210) & (b > 230))
    player_pos: dict[str, float] | None = None
    if px_idx.size >= 40:
        px = float(np.mean(px_idx))
        py = float(np.mean(py_idx))
        player_pos = {"x": round(px, 2), "y": round(py, 2)}
        entities.append({
            "entity_id": "player_0",
            "role": "player",
            "position": dict(player_pos),
            "bbox": {"x": float(px_idx.min()), "y": float(py_idx.min()),
                     "width": float(px_idx.max() - px_idx.min() + 1),
                     "height": float(py_idx.max() - py_idx.min() + 1)},
            "confidence": 0.99,
            "visible": True,
            "missing_frames": 0,
            "fresh": True,
            "frame_id": str(frame_id),
            "last_seen_frame_id": str(frame_id),
        })

    # 2. Red Circle AoE hazard detection via 8px-downsampled connected components (handles overlapping circles!)
    step = 8
    ds = rgb[::step, ::step]
    red_mask = (ds[:, :, 0] > 205) & (ds[:, :, 1] < 60) & (ds[:, :, 2] < 65)
    gh, gw = red_mask.shape
    visited = np.zeros_like(red_mask, dtype=bool)
    hazard_idx = 0
    for gy in range(gh):
        for gx in range(gw):
            if not red_mask[gy, gx] or visited[gy, gx]:
                continue
            q = deque([(gy, gx)])
            visited[gy, gx] = True
            pts: list[tuple[int, int]] = []
            while q:
                cy, cx = q.popleft()
                pts.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < gh and 0 <= nx < gw and red_mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        q.append((ny, nx))
            if len(pts) < 12:
                continue
            ys = [pt[0] * step for pt in pts]
            xs = [pt[1] * step for pt in pts]
            min_x, max_x = float(min(xs)), float(max(xs) + step)
            min_y, max_y = float(min(ys)), float(max(ys) + step)
            bw = max_x - min_x
            bh = max_y - min_y
            # If two overlapping red circles merged into an elongated blob (aspect > 1.35),
            # split cleanly into two circle lobes along the major axis so evasion sees both!
            if max(bw, bh) > min(bw, bh) * 1.35 and len(pts) >= 40:
                if bw >= bh:
                    mid = (min_x + max_x) * 0.5
                    sub_groups = (
                        [(x, y) for x, y in zip(xs, ys) if x <= mid],
                        [(x, y) for x, y in zip(xs, ys) if x > mid],
                    )
                else:
                    mid = (min_y + max_y) * 0.5
                    sub_groups = (
                        [(x, y) for x, y in zip(xs, ys) if y <= mid],
                        [(x, y) for x, y in zip(xs, ys) if y > mid],
                    )
                for sub in sub_groups:
                    if len(sub) < 8:
                        continue
                    sxs = [p[0] for p in sub]
                    sys_ = [p[1] for p in sub]
                    sx0, sx1 = float(min(sxs)), float(max(sxs) + step)
                    sy0, sy1 = float(min(sys_)), float(max(sys_) + step)
                    hazard_idx += 1
                    rad = max(sx1 - sx0, sy1 - sy0) * 0.5
                    entities.append({
                        "entity_id": f"hazard_{hazard_idx}",
                        "role": "hazard",
                        "position": {"x": round((sx0 + sx1) * 0.5, 2), "y": round((sy0 + sy1) * 0.5, 2)},
                        "radius": round(rad, 2),
                        "bbox": {"x": sx0, "y": sy0, "width": sx1 - sx0, "height": sy1 - sy0},
                        "confidence": 0.96,
                        "visible": True,
                        "missing_frames": 0,
                        "fresh": True,
                        "frame_id": str(frame_id),
                        "last_seen_frame_id": str(frame_id),
                    })
            else:
                hazard_idx += 1
                rad = max(bw, bh) * 0.5
                entities.append({
                    "entity_id": f"hazard_{hazard_idx}",
                    "role": "hazard",
                    "position": {"x": round((min_x + max_x) * 0.5, 2), "y": round((min_y + max_y) * 0.5, 2)},
                    "radius": round(rad, 2),
                    "bbox": {"x": min_x, "y": min_y, "width": bw, "height": bh},
                    "confidence": 0.97,
                    "visible": True,
                    "missing_frames": 0,
                    "fresh": True,
                    "frame_id": str(frame_id),
                    "last_seen_frame_id": str(frame_id),
                })

    # 3. Gold Shockwave banner detection (top band y=12..48, R>230, G>175, B<45)
    top_band = rgb[12:48, 250:710]
    gold_pixels = int(np.sum((top_band[:, :, 0] > 230) & (top_band[:, :, 1] > 175) & (top_band[:, :, 2] < 45)))
    jump_telegraph = gold_pixels >= 800
    if jump_telegraph:
        entities.append({
            "entity_id": "shockwave_telegraph",
            "role": "telegraph",
            "position": {"x": 480.0, "y": 30.0},
            "confidence": 0.99,
            "visible": True,
            "missing_frames": 0,
            "fresh": True,
            "frame_id": str(frame_id),
            "last_seen_frame_id": str(frame_id),
        })

    # 4. Boss core detection (magenta: R>200, G<55, B>205)
    by_idx, bx_idx = np.where((r > 200) & (g < 55) & (b > 205))
    if bx_idx.size >= 80:
        entities.append({
            "entity_id": "boss_0",
            "role": "boss",
            "position": {"x": round(float(np.mean(bx_idx)), 2), "y": round(float(np.mean(by_idx)), 2)},
            "bbox": {"x": float(bx_idx.min()), "y": float(by_idx.min()),
                     "width": float(bx_idx.max() - bx_idx.min() + 1),
                     "height": float(by_idx.max() - by_idx.min() + 1)},
            "confidence": 0.98,
            "visible": True,
            "missing_frames": 0,
            "fresh": True,
            "frame_id": str(frame_id),
            "last_seen_frame_id": str(frame_id),
        })

    return {
        "schema": "scene_state_v1",
        "frame_id": str(frame_id),
        "observed_at_ms": int(observed_at_ms),
        "coordinate_space": "window_client",
        "fresh": True,
        "player": {"position": dict(player_pos)} if player_pos is not None else {},
        "facts": {"boss": {"jump_telegraph": jump_telegraph}},
        "entities": entities,
    }


def _qimage_to_rgb_array(img: QImage) -> np.ndarray:
    rgb = img.convertToFormat(QImage.Format.Format_RGB888)
    ptr = rgb.constBits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape((rgb.height(), rgb.bytesPerLine()))
    return arr[:, : rgb.width() * 3].reshape((rgb.height(), rgb.width(), 3)).copy()


class _ArenaControlledInputBackend(InputBackend):
    """In-process controlled keyboard backend bound strictly to this synthetic Arena."""
    name = "boss_arena_controlled"

    def __init__(self, arena: BossArenaState, lock: threading.Lock, *, step_on_hold: bool = False) -> None:
        self._arena = arena
        self._lock = lock
        self._step_on_hold = step_on_hold
        self.dispatched_keys: list[str] = []

    def execute(self, request: InputRequest) -> InputResult:
        started = time.perf_counter()
        key = str(request.key or "").strip().lower()
        duration = max(0.0, float(request.duration or 0.0))
        if request.action == "key_press" and key:
            self.dispatched_keys.append(key)
            with self._lock:
                self._arena.press_key_down(key)
            try:
                if self._step_on_hold:
                    hold_s = max(0.04, duration)
                    steps = max(1, int(round(hold_s / 0.02)))
                    dt = hold_s / steps
                    for _ in range(steps):
                        with self._lock:
                            self._arena.step(dt)
                elif duration > 0.0:
                    time.sleep(duration)
            finally:
                with self._lock:
                    self._arena.press_key_up(key)
        elif request.action == "key_down" and key:
            self.dispatched_keys.append(key)
            with self._lock:
                self._arena.press_key_down(key)
        elif request.action == "key_up" and key:
            with self._lock:
                self._arena.press_key_up(key)
        return InputResult(
            ok=True,
            action=request.action,
            backend=self.name,
            target_mode=request.target_mode or "explicit",
            coordinate_space=request.coordinate_space or "window_client",
            key=key,
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
            dry_run=True,
        )


def run_canonical_boss_arena_demo(
    *,
    duration_s: float = 14.0,
    seed: int = 20261226,
    headless: bool = True,
    save_blueprint_path: Path | None = None,
) -> dict[str, Any]:
    """Run the compiled Boss Mechanic Avoidance Blueprint v2 through Koyori's Unique Runner.

    Koyori reads ONLY rendered RGB pixels from ``render_arena_image`` (zero oracle access).
    """
    app = QApplication.instance() or QApplication(sys.argv[:1])
    arena = BossArenaState(seed=seed)
    lock = threading.Lock()
    frame_counter = {"n": 0}

    max_cycles = max(80, int(duration_s * 11))
    project = build_boss_mechanic_avoidance_blueprint(
        bounds=PLAY_RECT,
        move_hold_s=0.16,
        safety_margin_px=30.0,
        escape_step_px=145.0,
        max_cycles=max_cycles,
        max_elapsed_ms=int(duration_s * 1000) if not headless else 60_000,
        cycle_wait_s=0.0 if headless else 0.025,
    )
    if save_blueprint_path is not None:
        save_blueprint_v2(project, save_blueprint_path)
    compiled = compile_blueprint_product(project, source_path=save_blueprint_path or Path("boss_mechanic_avoidance_demo.blueprint_v2.json"))

    backend = _ArenaControlledInputBackend(arena, lock, step_on_hold=headless)
    registry = default_input_backend_descriptor_registry().copy()
    registry.register(
        InputBackendDescriptor(
            backend_id=backend.name,
            label="Boss Arena Controlled Keyboard",
            description="In-process controlled keyboard backend bound strictly to the synthetic Boss Mechanic Arena.",
            supported_actions=("key_press", "key_down", "key_up"),
            supports_keyboard=True,
            actuation_authority_class="controlled_synthetic_arena",
            actuation_ownership_domain="synthetic_arena",
            actuation_target_scope="synthetic_arena",
            risk_level="low",
        )
    )
    input_service = InputService(descriptor_registry=registry)
    input_service.register_backend(backend)

    def input_executor(node, _plan) -> SimpleNamespace:
        meta = dict(node.params.get("__output_metadata") or {})
        key = str(node.params.get("key", "") or "").strip().lower()
        duration = float(meta.get("duration", node.params.get("duration", 0.0)) or 0.0)
        action_target = meta.get("action_target")
        with lock:
            if key == "space":
                arena.last_overlay_decision = "JUMP_TELEGRAPH (SPACE)"
                arena.last_overlay_target = None
            elif key in {"w", "a", "s", "d"}:
                arena.last_overlay_decision = f"EVADE_HAZARD ({key.upper()})"
                if isinstance(action_target, dict) and action_target.get("x") is not None and action_target.get("y") is not None:
                    arena.last_overlay_target = (float(action_target["x"]), float(action_target["y"]))
            elif key == "j":
                arena.last_overlay_decision = "SAFE_WINDOW (ATTACK J)"
                arena.last_overlay_target = None
        req = InputRequest(
            action=str(node.op or "key_press"),
            backend=backend.name,
            key=key,
            duration=duration,
            target_mode="explicit",
            coordinate_space="window_client",
            metadata={"boss_arena_demo": True},
        )
        res = input_service.execute(req)
        return SimpleNamespace(ok=res.ok, input_result=res.to_dict(), detail=res.error or "")

    def observe_pure_pixels(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        # Render at observation time. Never issue a new frame ID for a cached paint event.
        with lock:
            if headless:
                arena.step(0.03)
            observed_at_ms = time.monotonic_ns() // 1_000_000
            img = render_arena_image(arena, show_overlay=False)
        frame_counter["n"] += 1
        return extract_boss_arena_scene_from_rgb(
            _qimage_to_rgb_array(img), frame_id=frame_counter["n"], observed_at_ms=observed_at_ms,
        )

    max_runner_steps = max(4000, max_cycles * 18)

    if headless:
        run_res = run_minimal_runtime_plan(
            compiled.plan,
            max_steps=max_runner_steps,
            input_executor=input_executor,
            scene_state_provider=observe_pure_pixels,
        )
        return {
            "ok": bool(run_res.ok and not arena.held_keys),
            "mode": "headless",
            "unique_runner_used": True,
            "pure_pixel_observation_only": True,
            "frames_observed": frame_counter["n"],
            "terminal_input_release_confirmed": len(arena.held_keys) == 0,
            "scorecard": arena.scorecard(),
            "dispatched_key_count": len(backend.dispatched_keys),
            "error": "" if run_res.ok else str(run_res.error or ""),
        }

    from automation_studio.runtime_plan.run_control import create_run_control

    control = create_run_control()
    window = _BossArenaWindow(arena, lock, interactive=False)
    window.show()
    result_holder: dict[str, Any] = {}

    def runner_thread() -> None:
        run_res = run_minimal_runtime_plan(
            compiled.plan,
            max_steps=max_runner_steps,
            input_executor=input_executor,
            scene_state_provider=observe_pure_pixels,
            run_control=control,
        )
        result_holder["run_res"] = run_res

    worker = threading.Thread(target=runner_thread, daemon=True)
    worker.start()

    stop_timer = QTimer()
    stop_timer.setInterval(120)

    def check_done() -> None:
        if not worker.is_alive():
            stop_timer.stop()
            QTimer.singleShot(900, window.close)

    stop_timer.timeout.connect(check_done)
    stop_timer.start()
    app.exec()
    stop_timer.stop()
    if worker.is_alive():
        control.request_cancel("arena_closed")
    worker.join()
    run_res = result_holder.get("run_res")
    return {
        "ok": bool(run_res and run_res.ok and not arena.held_keys),
        "mode": "demo",
        "unique_runner_used": True,
        "pure_pixel_observation_only": True,
        "frames_observed": frame_counter["n"],
        "terminal_input_release_confirmed": run_res is not None and not arena.held_keys,
        "scorecard": arena.scorecard(),
        "dispatched_key_count": len(backend.dispatched_keys),
    }


class _BossArenaWindow(QWidget):
    def __init__(
        self,
        arena: BossArenaState,
        lock: threading.Lock,
        *,
        interactive: bool,
    ) -> None:
        super().__init__()
        self._arena = arena
        self._lock = lock
        self._interactive = interactive
        self._last_tick = time.perf_counter()
        self.setWindowTitle("Koyori · 2D Boss Mechanic Arena (Red Circle + Shockwave Jump)")
        self.setFixedSize(ARENA_W, ARENA_H)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)

    def _tick(self) -> None:
        now = time.perf_counter()
        dt = now - self._last_tick
        self._last_tick = now
        with self._lock:
            self._arena.step(dt)
            img = render_arena_image(self._arena, show_overlay=not self._interactive)
        self._image = img
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        if hasattr(self, "_image"):
            painter.drawImage(0, 0, self._image)
        painter.end()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self._interactive or event.isAutoRepeat():
            return
        key_map = {
            Qt.Key.Key_W: "w", Qt.Key.Key_A: "a", Qt.Key.Key_S: "s", Qt.Key.Key_D: "d",
            Qt.Key.Key_Up: "w", Qt.Key.Key_Down: "s", Qt.Key.Key_Left: "a", Qt.Key.Key_Right: "d",
            Qt.Key.Key_Space: "space", Qt.Key.Key_J: "j",
        }
        if key := key_map.get(event.key()):
            with self._lock:
                self._arena.press_key_down(key)

    def keyReleaseEvent(self, event) -> None:  # noqa: N802
        if not self._interactive or event.isAutoRepeat():
            return
        key_map = {
            Qt.Key.Key_W: "w", Qt.Key.Key_A: "a", Qt.Key.Key_S: "s", Qt.Key.Key_D: "d",
            Qt.Key.Key_Up: "w", Qt.Key.Key_Down: "s", Qt.Key.Key_Left: "a", Qt.Key.Key_Right: "d",
        }
        if key := key_map.get(event.key()):
            with self._lock:
                self._arena.press_key_up(key)


def main() -> int:
    parser = argparse.ArgumentParser(description="Koyori Open-Source 2D Boss Mechanic Arena Demo")
    parser.add_argument("--mode", choices=("demo", "interactive", "headless"), default="demo")
    parser.add_argument("--duration-s", type=float, default=16.0)
    parser.add_argument("--seed", type=int, default=20261226)
    parser.add_argument("--save-blueprint", type=str, default="")
    args = parser.parse_args()
    if args.mode == "interactive":
        app = QApplication.instance() or QApplication(sys.argv[:1])
        win = _BossArenaWindow(BossArenaState(seed=args.seed), threading.Lock(), interactive=True)
        win.show()
        return app.exec()
    summary = run_canonical_boss_arena_demo(
        duration_s=args.duration_s,
        seed=args.seed,
        headless=(args.mode == "headless"),
        save_blueprint_path=Path(args.save_blueprint) if args.save_blueprint else None,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] and summary["scorecard"]["hits_taken"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
