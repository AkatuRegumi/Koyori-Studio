"""Parallax Outpost. Original third-person pixel arena, isolated from desktop input."""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.input_backend_registry import InputBackendDescriptor, default_input_backend_descriptor_registry
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.services.input_service import InputBackend, InputRequest, InputResult, InputService

EXAMPLE = ROOT / "examples/perspective_3d_combat_evasion_demo.blueprint_v2.json"
W, H, FOCAL = 960, 540, 530.
EYE, FOLLOW = 1.82, 4.2
CORE, MARK, ARROW = (255, 66, 196), (87, 255, 145), (255, 178, 51)
ICE, WHITE, INK = (96, 230, 243), (231, 249, 255), (10, 21, 42)
RED, GOLD = (249, 47, 57), (255, 210, 60)


class Arena:
    """World physics, collision and referee. Only the renderer needs access to world geometry."""

    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.x, self.z = 0., 0.
        self.yaw = self.rng.choice((-1, 1)) * self.rng.uniform(1.35, 2.85)
        self.pitch = self.rng.uniform(-.04, .23)
        self.boss_z = self.rng.uniform(11., 15.)
        self.phase = self.rng.uniform(0., math.tau)
        self.t = self.air_until = self.cooldown = self.flash = 0.
        self.next_circle = self.rng.uniform(2., 2.7)
        self.next_wave = self.next_circle + 2.2
        self.circle = None
        self.held: set[str] = set()
        self.hits = self.escapes = self.jumps = self.shots = self.damage = 0

    def boss(self):
        return 2.15 * math.sin(.77 * self.t + self.phase), 1.23 + .16 * math.cos(2.1 * self.t), self.boss_z

    @property
    def wave(self):
        return self.next_wave - self.t <= .48

    def turn(self, dx, dy):
        self.yaw += dx * .002
        self.pitch = min(.53, max(-.085, self.pitch + dy * .002))

    def down(self, key):
        self.held.add(key)
        if key == "space" and self.t >= self.cooldown:
            self.air_until = self.t + .69
            self.cooldown = self.t + .86
        if key == "j" and self.t >= self.flash:
            self.flash = self.t + .12
            self.shots += 1
            x, y, z = self.boss()
            x, z = x - self.x, z - self.z
            side = x * math.cos(self.yaw) - z * math.sin(self.yaw)
            forward = x * math.sin(self.yaw) + z * math.cos(self.yaw)
            vertical = y - EYE + (forward + FOLLOW) * math.tan(self.pitch)
            if 2.4 <= forward <= 8 and math.hypot(side, vertical) < .64:
                self.damage += 1

    def advance(self, dt):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        forward = int("w" in self.held) - int("s" in self.held)
        side = int("d" in self.held) - int("a" in self.held)
        stride = 5.9 * dt / max(1., math.hypot(side, forward))
        self.x += (s * forward + c * side) * stride
        self.z += (c * forward - s * side) * stride
        self.t += dt
        if self.circle is None and self.t >= self.next_circle:
            self.circle = (self.x + self.rng.uniform(-.48, .48), self.z + self.rng.uniform(-.2, .45),
                           self.rng.uniform(1.32, 1.68))
        if self.circle and self.t >= self.next_circle + .92:
            x, z, radius = self.circle
            if math.hypot(self.x - x, self.z - z) <= radius:
                self.hits += 1
            else:
                self.escapes += 1
            self.circle = None
            self.next_circle += 4.35
        if self.t >= self.next_wave:
            if self.air_until > self.t:
                self.jumps += 1
            else:
                self.hits += 1
            self.next_wave += 4.35


class Camera:
    def __init__(self, world):
        self.x, self.z = world.x, world.z
        self.c, self.s = math.cos(world.yaw), math.sin(world.yaw)
        self.cp, self.sp = math.cos(world.pitch), math.sin(world.pitch)

    def project(self, x, y, z):
        x, z = x - self.x, z - self.z
        side = x * self.c - z * self.s
        fwd = x * self.s + z * self.c + FOLLOW
        depth = fwd * self.cp - (y - EYE) * self.sp
        if depth <= .18:
            return None
        return (round(W / 2 + FOCAL * side / depth),
                round(H / 2 - FOCAL * ((y - EYE) * self.cp + fwd * self.sp) / depth))

    def footprint(self, x, z, radius):
        return np.array([p for i in range(64)
                         if (p := self.project(x + radius * math.sin(i * math.tau / 64), 0,
                                               z + radius * math.cos(i * math.tau / 64)))], dtype=np.int32)


def _text(rgb, text, x, y, size=.48, color=WHITE, weight=1):
    cv2.putText(rgb, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, size, color, weight, cv2.LINE_AA)


def _poly(rgb, points, color):
    cv2.fillConvexPoly(rgb, np.asarray(points, np.int32), color, lineType=cv2.LINE_AA)


def _ground(rgb, cam, world):
    horizon = round(H / 2 - FOCAL * math.tan(world.pitch))
    t = np.arange(H)[:, None, None]
    sky = np.array([30, 33, 77]) + np.clip(t / max(1, horizon), 0, 1) * [217, 112, 76]
    floor = np.array([70, 83, 118]) - np.clip((t - horizon) / (H - horizon), 0, 1) * [54, 51, 60]
    rgb[:] = np.where(t < horizon, sky, floor)
    # Distant parallax skyline, sun and a fine orbital arc.
    sun = (int((W * .75 - world.yaw * 320) % 1950), horizon - 88)
    cv2.ellipse(rgb, sun, (257, 64), -24, 0, 360, (242, 171, 161), 1, cv2.LINE_AA)
    cv2.circle(rgb, sun, 44, (255, 219, 163), -1, cv2.LINE_AA)
    for layer, col in enumerate(((128, 91, 139), (68, 70, 115), (43, 58, 91))):
        for i in range(38):
            u = round((i * 42 - world.yaw * (260 + 25 * layer)) % 1596) - 42
            if u > W:
                continue
            h = int(9 + (1 + math.sin(i * 3.61 + layer)) * (46 - 14 * layer))
            cv2.rectangle(rgb, (u, horizon - h), (u + 45, horizon), col, -1)
            if layer == 2 and i % 3 == 0:
                cv2.line(rgb, (u + 9, horizon - h), (u + 9, horizon - h - 20), col, 2)
                cv2.line(rgb, (u + 11, horizon - h + 3), (u + 35, horizon - h + 3), ICE, 1)
    # Both families of grid lines are fixed in world space. Clip at the near plane.
    for i in range(-24, 25):
        for swap in (True, False):
            pts = []
            for j in (-25, 25):
                x, z = (i, j) if swap else (j, i)
                pts.append((round(world.x) + x, round(world.z) + z))
            (x0, z0), (x1, z1) = pts
            d0 = (x0 - world.x) * cam.s + (z0 - world.z) * cam.c + FOLLOW
            d1 = (x1 - world.x) * cam.s + (z1 - world.z) * cam.c + FOLLOW
            if max(d0, d1) <= .8:
                continue
            if min(d0, d1) < .8:
                t = (.8 - d0) / (d1 - d0)
                pts[int(d1 < d0)] = x0 + t * (x1 - x0), z0 + t * (z1 - z0)
            a, b = (cam.project(x, 0, z) for x, z in pts)
            if a and b:
                col = (62, 112, 145) if (round(world.x if swap else world.z) + i) % 5 == 0 else (51, 76, 109)
                cv2.line(rgb, a, b, col, 1, cv2.LINE_AA)


def _sentinel(rgb, cam, world):
    x, y, z = world.boss()
    p = cam.project(x, y, z)
    if p is None or not (28 <= p[0] < W - 28 and 44 <= p[1] < H - 44):
        bearing = math.atan2(x - world.x, z - world.z) - world.yaw
        right = math.sin(bearing) >= 0
        u, sign = (W - 16, 1) if right else (16, -1)
        v = H // 2
        _poly(rgb, [(u, v), (u - sign * 22, v - 14), (u - sign * 22, v + 14)], ARROW)
        return
    shadow = cam.footprint(x, z, 1.42)
    if len(shadow) >= 3:
        _poly(rgb, shadow, (31, 36, 68))
        cv2.polylines(rgb, [shadow], True, (179, 111, 180), 2, cv2.LINE_AA)
    # Faceted, floating sentry. Its two articulated fins orbit the 3D core.
    faces = []
    def octahedron(cx, cy, cz, rx, ry, rz, phase, palette):
        ring = [(cx + rx * math.cos(phase + i * math.pi / 2), cy,
                 cz + rz * math.sin(phase + i * math.pi / 2)) for i in range(4)]
        for side in (-1, 1):
            for i in range(4):
                verts = (ring[i], ring[(i + 1) % 4], (cx, cy + side * ry, cz))
                depths = [(a - cam.x) * cam.s + (c - cam.z) * cam.c for a, _, c in verts]
                points = [cam.project(*xyz) for xyz in verts]
                if None not in points:
                    faces.append((sum(depths), points, palette[(i + side) % len(palette)]))

    octahedron(x, y, z, 1.1, 1.55, 1.08, world.t * .57,
               ((35, 27, 64), (148, 85, 161), (84, 54, 121), (56, 47, 98)))
    for sign in (-1, 1):
        orbit = .62 * math.sin(world.t * 1.27)
        octahedron(x + sign * 1.32 * math.cos(orbit), y + .37 * math.sin(world.t * 3 + sign), z + sign * orbit,
                   .55, 1.09, .63, world.t, ((181, 86, 115), (104, 35, 87), (250, 131, 99), (71, 37, 80)))
    for _, points, color in sorted(faces, reverse=True):
        _poly(rgb, points, color)
        cv2.polylines(rgb, [np.int32(points)], True, (219, 123, 183), 1, cv2.LINE_AA)
    u, v = p
    rim = cam.project(x + cam.c * .5, y, z - cam.s * .5)
    radius = max(3, rim[0] - u)
    cv2.circle(rgb, p, radius + 5, INK, -1, cv2.LINE_AA)
    cv2.circle(rgb, p, radius, CORE, -1, cv2.LINE_AA)
    cv2.circle(rgb, p, round(radius * .52), (252, 207, 248), -1, cv2.LINE_AA)
    cv2.circle(rgb, p, radius + 3, WHITE if world.flash > world.t else (169, 134, 242), 1, cv2.LINE_AA)


def render_rgb(world: Arena) -> np.ndarray:
    cam = Camera(world)
    rgb = np.empty((H, W, 3), dtype=np.uint8)
    _ground(rgb, cam, world)
    _sentinel(rgb, cam, world)
    if world.circle:
        x, z, radius = world.circle
        outline = cam.footprint(x, z, radius)
        if len(outline) >= 3:
            _poly(rgb, outline, (151, 33, 62))
            cv2.polylines(rgb, [outline], True, RED, 5, cv2.LINE_AA)
            inner = cam.footprint(x, z, radius * (world.t - world.next_circle) / .92)
            if len(inner) >= 3:
                cv2.polylines(rgb, [inner], True, (255, 123, 88), 2, cv2.LINE_AA)
    u, v = cam.project(world.x, 0., world.z)
    cv2.ellipse(rgb, (u, v), (41, 12), 0, 0, 360, (12, 21, 43), -1)
    rise = max(0., world.air_until - world.t) / .69
    foot = v - 9 - round(235 * rise * (1 - rise))
    for side in (-1, 1):
        _poly(rgb, [(u + side * 20, foot - 42), (u + side * 16, foot),
                    (u + side * 5, foot), (u, foot - 37)], (40, 44, 71))
        _poly(rgb, [(u, foot - 56), (u + side * 34, foot - 76), (u + side * 46, foot - 50),
                    (u + side * 31, foot - 38)], (30, 116, 157))
        cv2.line(rgb, (u + side * 34, foot - 73), (u + side * 42, foot - 52), ICE, 3, cv2.LINE_AA)
    _poly(rgb, [(u - 23, foot - 75), (u + 23, foot - 75), (u + 13, foot - 24), (u - 13, foot - 24)], INK)
    _poly(rgb, [(u - 15, foot - 67), (u + 15, foot - 67), (u, foot - 43)], ICE)
    cv2.circle(rgb, (u, foot - 86), 18, (18, 38, 69), -1, cv2.LINE_AA)
    cv2.ellipse(rgb, (u, foot - 88), (15, 11), 0, 175, 365, (72, 182, 217), 3, cv2.LINE_AA)
    cv2.ellipse(rgb, (u, v), (19, 4), 0, 0, 360, MARK, -1, cv2.LINE_AA)
    for sign in (-1, 1):
        cv2.line(rgb, (W//2 + sign * 8, H//2), (W//2 + sign * 17, H//2), WHITE, 2)
        cv2.line(rgb, (W//2, H//2 + sign * 8), (W//2, H//2 + sign * 17), WHITE, 2)
    if world.flash > world.t:
        cv2.line(rgb, (u + 27, foot - 50), (W//2, H//2), (202, 250, 255), 3, cv2.LINE_AA)
    cv2.rectangle(rgb, (0, 0), (W, 41), INK, -1)
    _text(rgb, "K / 03", 20, 26, .53, ICE, 2)
    _text(rgb, "PARALLAX  //  OUTPOST", 107, 26, .52)
    _text(rgb, f"T + {world.t:05.1f}     STRIKES  {world.damage:02}     HITS  {world.hits:02}", 618, 26, .46, ICE)
    _text(rgb, "WASD   MOVE     /     MOUSE   LOOK     /     SPACE   JUMP     /     J   FIRE", 22, H - 13, .4)
    if world.wave:
        cv2.rectangle(rgb, (2, 44), (W - 3, H - 3), GOLD, 5)
        _poly(rgb, [(294, 60), (666, 60), (636, 97), (324, 97)], GOLD)
        _text(rgb, "SHOCKWAVE    /    JUMP", 357, 85, .64, INK, 2)
    return rgb


def observe_rgb(rgb: np.ndarray, frame_id: int, observed_at_ms: float) -> dict:
    """The observation boundary. Dimensions, connected components and cues come only from RGB."""
    h, w = rgb.shape[:2]

    def region(color, minimum):
        mask = cv2.inRange(rgb, color, color)
        if cv2.countNonZero(mask) < minimum:
            return None
        x, y, width, height = cv2.boundingRect(mask)
        return {"x": x, "y": y, "width": width, "height": height}

    def center(rect):
        return {"x": rect["x"] + rect["width"] / 2, "y": rect["y"] + rect["height"] / 2}

    feet = region(MARK, 30)
    entities = []
    for color, minimum, role in ((CORE, 45, "boss"), (ARROW, 50, "target_bearing"), (RED, 90, "hazard")):
        rect = region(color, minimum)
        if rect:
            entities.append({"entity_id": role, "role": role, "position": center(rect), "bbox": rect,
                             "visible": True, "last_seen_frame_id": str(frame_id)})
    return {
        "schema": "scene_state_v1", "coordinate_space": "window_client",
        "viewport": {"x": 0, "y": 0, "width": w, "height": h},
        "frame_id": str(frame_id), "observed_at_ms": observed_at_ms, "fresh": True,
        "player": {"position": center(feet)} if feet else {}, "entities": entities,
        "facts": {"boss": {"jump_telegraph": region(GOLD, 800) is not None}},
    }


class ArenaInput(InputBackend):
    """Only the simulated avatar receives events. No HWND, cursor or OS keyboard."""
    name = "perspective_arena"

    def __init__(self, world, advance):
        self.world = world
        self.advance = advance
        self.commands = Counter()
        self.releases = 0

    def execute(self, request):
        if request.action == "mouse_move_relative":
            params = request.metadata
            steps = params["steps"]
            for i in range(1, steps + 1):
                dx, dy = (round(v * i / steps) - round(v * (i - 1) / steps)
                          for v in (params["dx"], params["dy"]))
                self.world.turn(dx, dy)
                if i < steps:
                    self.advance(params["step_interval_ms"] / 1000)
            self.commands[request.action] += 1
        elif request.action == "key_press":
            self.commands[request.key] += 1
            self.world.down(request.key)
            try:
                self.advance(request.duration)
            finally:
                self.world.held.remove(request.key)
                self.releases += 1
        else:
            raise ValueError(request.action)
        return InputResult(ok=True, backend=self.name, action=request.action, key=request.key,
                           dry_run=True, metadata={"simulated": True})


class ArenaWindow(QWidget):
    def __init__(self, world, *, interactive):
        super().__init__()
        self.setWindowTitle("Koyori  /  Parallax Outpost")
        self.setFixedSize(W, H)
        self.world = world
        self.interactive = interactive
        self.previous_mouse = None
        self.setMouseTracking(interactive)
        self.frame = render_rgb(world)
        if interactive:
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.last = time.monotonic()
            self.timer.start(16)

    def tick(self):
        now = time.monotonic()
        self.world.advance(min(.05, now - self.last))
        self.last = now
        self.display(render_rgb(self.world))

    def display(self, rgb):
        self.frame = rgb
        self.update()

    def paintEvent(self, _event):
        image = QImage(self.frame.data, W, H, self.frame.strides[0], QImage.Format.Format_RGB888)
        painter = QPainter(self)
        painter.drawImage(0, 0, image)
        painter.end()

    def mouseMoveEvent(self, event):
        if self.interactive:
            pos = event.position()
            if self.previous_mouse is not None:
                delta = pos - self.previous_mouse
                self.world.turn(delta.x() * 4, delta.y() * 3)
            self.previous_mouse = pos

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        elif self.interactive and not event.isAutoRepeat():
            if event.key() == Qt.Key.Key_Space:
                self.world.down("space")
            elif event.key() in (Qt.Key.Key_W, Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D, Qt.Key.Key_J):
                self.world.down(chr(event.key()).lower())

    def keyReleaseEvent(self, event):
        if self.interactive and not event.isAutoRepeat():
            if event.key() == Qt.Key.Key_Space:
                self.world.held.discard("space")
            elif event.key() in (Qt.Key.Key_W, Qt.Key.Key_A, Qt.Key.Key_S, Qt.Key.Key_D, Qt.Key.Key_J):
                self.world.held.discard(chr(event.key()).lower())

    def focusOutEvent(self, event):
        if self.interactive:
            self.world.held.clear()
            self.previous_mouse = None
        super().focusOutEvent(event)


def run_demo(seed=7, *, headless=True):
    from automation_studio.runtime_plan.run_control import create_run_control

    world = Arena(seed)
    app = window = None
    if not headless:
        app = QApplication.instance() or QApplication(sys.argv[:1])
        window = ArenaWindow(world, interactive=False)
        window.show()
    plan = compile_blueprint_product(load_blueprint_v2(EXAMPLE), source_path=EXAMPLE).plan
    control = create_run_control()
    started = time.monotonic()

    def advance(seconds):
        # Fixed simulation clock for both modes. Presentation does not change decisions.
        while seconds > 0:
            dt = min(1/60, seconds)
            world.advance(dt)
            seconds -= dt
            if window is not None:
                window.display(render_rgb(world))
                app.processEvents()
                if not window.isVisible():
                    control.request_cancel("arena_closed")
                    return
                time.sleep(max(0., started + world.t - time.monotonic()))

    backend = ArenaInput(world, advance)
    descriptors = default_input_backend_descriptor_registry().copy()
    descriptors.register(InputBackendDescriptor(
        backend_id=backend.name, label="Parallax Outpost", description="In-process simulation only",
        supported_actions=("key_press", "mouse_move_relative"), supports_keyboard=True, supports_mouse=True,
        actuation_authority_class="controlled_synthetic_arena", actuation_ownership_domain="synthetic_arena",
        actuation_target_scope="synthetic_arena", risk_level="low",
    ))
    service = InputService(descriptor_registry=descriptors)
    service.register_backend(backend)

    def execute(node, _plan):
        meta = node.params.get("__output_metadata", {})
        result = service.execute(InputRequest(
            backend=backend.name, action=node.op, key=node.params.get("key", ""),
            duration=meta.get("duration", node.params.get("duration", 0.)), metadata=meta,
        ))
        return SimpleNamespace(ok=result.ok, input_result=result.to_dict(), detail=result.error)

    frame = 0
    first_bearing = first_lock = None

    def sample(**_):
        nonlocal frame, first_bearing, first_lock
        advance(.04)
        frame += 1
        scene = observe_rgb(render_rgb(world), frame, time.monotonic_ns() / 1_000_000)
        roles = {e["role"] for e in scene["entities"]}
        if "target_bearing" in roles and first_bearing is None:
            first_bearing = frame
        if "boss" in roles and first_lock is None:
            first_lock = frame
        return scene

    result = run_minimal_runtime_plan(plan, input_executor=execute, scene_state_provider=sample,
                                      run_control=control, max_steps=2000)
    if window is not None:
        window.close()
    commands = backend.commands
    released = not world.held and backend.releases == sum(commands.values()) - commands["mouse_move_relative"]
    acquired = first_bearing == 1 and first_lock is not None and first_lock > 1 and commands["mouse_move_relative"] > 0
    passed = (result.ok and acquired and released and world.hits == 0 and world.escapes >= 2
              and world.jumps >= 2 and world.damage > 0)
    return {
        "ok": passed, "seed": seed, "mode": "headless" if headless else "demo",
        "runner_ok": result.ok, "error": result.error, "frames": frame, "simulation_s": round(world.t, 3),
        "first_bearing_frame": first_bearing, "first_target_frame": first_lock, "acquired": acquired,
        "terminal_input_release_confirmed": released, "actions": dict(commands),
        "scorecard": {"red_circles_dodged": world.escapes, "shockwaves_jumped": world.jumps,
                      "hits_taken": world.hits, "attacks": world.shots, "strikes": world.damage,
                      "held_keys_at_end": sorted(world.held)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("demo", "interactive", "headless"), default="demo")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.mode == "interactive":
        app = QApplication(sys.argv[:1])
        window = ArenaWindow(Arena(args.seed), interactive=True)
        window.show()
        return app.exec()
    result = run_demo(args.seed, headless=args.mode == "headless")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
