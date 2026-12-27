"""Independent Boss Trial window. The blueprint sees only its rendered pixels."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import random
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout,
    QHBoxLayout, QLabel, QPushButton, QSpinBox, QWidget,
)

from tools.random_target_tracking_host import (
    paint_player, planar_player_position, window_key, write_external_report,
)


TITLE = "Koyori Boss Trial"
MAP_TOP = 100
MAP_WIDTH = 700
MAP_HEIGHT = 420
DEFAULT_SPEED = 340
BOSS = (500, 240)
BOSS_RANGE = 100
HP_PRESETS = {"短战": 160, "标准": 550, "压力": 1600}
CUES = {"RESET": "#19B9D6", "IN RANGE": "#DFA624", "CLEAR": "#2DD95F", "TRAVEL": "#303F50"}


@dataclass(frozen=True)
class Skill:
    damage: int
    cooldown_ms: int
    effect_ms: int


DEFAULT_SKILLS = {
    str(key): Skill(damage, cooldown, duration)
    for key, (damage, cooldown, duration) in enumerate(
        [(5, 1000, 150), (12, 3000, 300), (25, 6000, 600),
         (50, 10000, 1000), (90, 16000, 1500), (170, 25000, 2000)],
        start=1,
    )
}


class BossTrial:
    width = MAP_WIDTH
    height = MAP_HEIGHT
    half_player = 14
    normalize_diagonal = True

    def __init__(self, *, seed, boss_hp, speed, skills, now):
        self.seed = seed
        self.boss_hp = self.max_hp = boss_hp
        self.speed_x = self.speed_y = speed
        self.skills = dict(skills)
        rng = random.Random(seed)
        self.spawn = (rng.uniform(30, self.width - 30), rng.uniform(30, self.height - 30))
        self.player_x, self.player_y = self.spawn
        self.started_at = self.last_time = now
        self.reset_at = self.zone_at = self.zone_after_reset_at = self.clear_at = None
        self.held = set()
        self.unconfirmed = set()
        self.key_events = []
        self.focus_events = []
        self.skill_events = []
        self.cooldown_violations = []
        self.damage_events = []
        self.overlaps = []
        self.active = []
        self.ready_at = {}
        self.path = []
        self._record_position(now)

    @property
    def at_corner(self):
        return self.player_x <= 38 and self.player_y <= 38

    @property
    def in_range(self):
        return math.hypot(self.player_x - BOSS[0], self.player_y - BOSS[1]) <= BOSS_RANGE

    @property
    def cue(self):
        if self.clear_at is not None:
            return "CLEAR"
        if self.in_range:
            return "IN RANGE"
        return "RESET" if self.at_corner else "TRAVEL"

    def elapsed(self, now):
        return round((now - self.started_at) * 1000, 3)

    def _record_position(self, now):
        self.path.append({"at_ms": self.elapsed(now), "x": self.player_x, "y": self.player_y})
        if self.at_corner and self.reset_at is None:
            self.reset_at = now
        if self.in_range:
            if self.zone_at is None:
                self.zone_at = now
            if self.reset_at is not None and self.zone_after_reset_at is None:
                self.zone_after_reset_at = now

    def _move_until(self, now):
        position = planar_player_position(self, now - self.last_time)
        self.last_time = now
        if position != (self.player_x, self.player_y):
            self.player_x, self.player_y = position
            self._record_position(now)

    def advance(self, now):
        while self.active and self.active[0][0] <= now:
            due, cast_id, key = self.active.pop(0)
            self._move_until(due)
            hit = self._skill_hit(cast_id, key)
            damage = min(self.boss_hp, self.skills[key].damage) if hit else 0
            self.boss_hp -= damage
            self.skill_events.append({"cast_id": cast_id, "key": key, "event": "effect_end",
                                      "at_ms": self.elapsed(due), "in_range": hit,
                                      "damage": damage})
            if damage:
                self.damage_events.append({"cast_id": cast_id, "key": key,
                                           "at_ms": self.elapsed(due), "damage": damage,
                                           "hp_after": self.boss_hp})
                if self.boss_hp == 0:
                    self.clear_at = due
        self._move_until(now)

    def _skill_hit(self, cast_id, key):
        return self.in_range

    def _can_cast(self):
        return self.in_range

    def _cast_evidence(self, cast_id, key):
        return {}

    def key(self, key, down, now):
        self.advance(now)
        matched = key in self.held or key in self.unconfirmed
        self.key_events.append({"at_ms": self.elapsed(now), "key": key, "down": down,
                                "matched_down": matched if not down else None})
        if not down:
            self.held.discard(key)
            self.unconfirmed.discard(key)
            return
        if key in self.held:
            return
        self.held.add(key)
        if key not in self.skills:
            return
        remaining = max(0., (self.ready_at.get(key, now) - now) * 1000)
        can_cast = self._can_cast()
        if self.clear_at is not None or not can_cast or remaining > 0:
            reason = "clear" if self.clear_at is not None else "out_of_range" if not can_cast else "cooldown"
            row = {"key": key, "at_ms": self.elapsed(now), "event": "rejected",
                   "reason": reason, "remaining_ms": round(remaining, 3)}
            self.skill_events.append(row)
            if remaining > 0 and self.clear_at is None:
                self.cooldown_violations.append(row)
            return
        skill = self.skills[key]
        cast_id = len(self.skill_events) + 1
        self.ready_at[key] = now + skill.cooldown_ms / 1000
        due = now + skill.effect_ms / 1000
        for other_due, other_id, _ in self.active:
            self.overlaps.append({"casts": [other_id, cast_id], "at_ms": self.elapsed(now),
                                  "overlap_ms": round((min(due, other_due) - now) * 1000, 3)})
        self.active.append((due, cast_id, key))
        self.active.sort()
        self.skill_events.append({"cast_id": cast_id, "key": key, "event": "cast",
                                  "at_ms": self.elapsed(now), "effect_due_ms": self.elapsed(due),
                                  "cooldown_until_ms": self.elapsed(self.ready_at[key]),
                                  **self._cast_evidence(cast_id, key)})

    def focus_lost(self, now):
        self.advance(now)
        self.focus_events.append({"at_ms": self.elapsed(now), "held": sorted(self.held)})
        self.unconfirmed.update(self.held)
        self.held.clear()

    def report(self):
        return {
            "schema": "koyori_external_boss_trial_v1", "scenario": "boss_trial",
            "seed": self.seed, "spawn": self.spawn, "move_speed": self.speed_x,
            "boss_hp_max": self.max_hp, "boss_hp_final": self.boss_hp,
            "reset_reached": self.reset_at is not None, "boss_zone_reached": self.zone_at is not None,
            "reset_at_ms": self.elapsed(self.reset_at) if self.reset_at is not None else None,
            "boss_zone_at_ms": self.elapsed(self.zone_at) if self.zone_at is not None else None,
            "boss_zone_after_reset_at_ms": (
                self.elapsed(self.zone_after_reset_at) if self.zone_after_reset_at is not None else None),
            "clear": self.clear_at is not None,
            "clear_at_ms": self.elapsed(self.clear_at) if self.clear_at is not None else None,
            "elapsed_ms": self.elapsed(self.last_time if self.clear_at is None else self.clear_at),
            "path": self.path, "key_events": self.key_events, "focus_events": self.focus_events,
            "skill_config": {key: vars(skill) for key, skill in self.skills.items()},
            "skill_events": self.skill_events, "cooldown_violations": self.cooldown_violations,
            "damage_events": self.damage_events, "effect_overlaps": self.overlaps,
            "active_casts": [cast_id for _, cast_id, _ in self.active],
            "input_release_state": {"held": sorted(self.held), "unconfirmed": sorted(self.unconfirmed)},
        }


def paint_trial(painter, world):
    painter.fillRect(0, 0, MAP_WIDTH, MAP_TOP + MAP_HEIGHT, QColor("#151B24"))
    painter.fillRect(0, 0, 56, 48, QColor(CUES[world.cue]))
    painter.setFont(QFont("Segoe UI", 17, QFont.Weight.Bold))
    painter.setPen(QColor("#E9F1FA"))
    painter.drawText(71, 33, world.cue)
    painter.setFont(QFont("Segoe UI", 10))
    painter.drawText(220, 29, f"Boss HP {world.boss_hp} / {world.max_hp}")
    painter.fillRect(220, 38, 454, 12, QColor("#303949"))
    painter.fillRect(220, 38, round(454 * world.boss_hp / world.max_hp), 12, QColor("#EF5263"))
    painter.drawText(18, 74, "WASD 移动  ·  1–6 施放  ·  左上复位  ·  进入 Boss 范围后战斗")
    painter.translate(0, MAP_TOP)
    painter.setPen(QColor("#697F9A"))
    painter.drawRect(1, 1, MAP_WIDTH - 3, MAP_HEIGHT - 3)
    painter.fillRect(12, 12, 44, 44, QColor("#235363"))
    painter.drawText(64, 35, "复位区")
    painter.setPen(QColor("#BD8630"))
    painter.setBrush(QColor("#332B24"))
    painter.drawEllipse(QRectF(BOSS[0] - BOSS_RANGE, BOSS[1] - BOSS_RANGE, 2 * BOSS_RANGE, 2 * BOSS_RANGE))
    painter.setBrush(QColor("#C64E61") if world.boss_hp else QColor("#6B5161"))
    painter.drawEllipse(QRectF(BOSS[0] - 20, BOSS[1] - 20, 40, 40))
    paint_player(painter, world.player_x, world.player_y, world.half_player)
    painter.setPen(QColor("#E9F1FA"))
    painter.drawText(18, MAP_HEIGHT - 15, f"Seed {world.seed}  ·  活跃效果 {len(world.active)}  ·  伤害事件 {len(world.damage_events)}")


class BossTrialWindow(QWidget):
    def __init__(self, world, report_path):
        super().__init__()
        self.world = world
        self.report_path = report_path
        self.setWindowTitle(TITLE)
        self.setFixedSize(MAP_WIDTH, MAP_TOP + MAP_HEIGHT + 48)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        controls = QWidget(self)
        controls.setGeometry(0, MAP_TOP + MAP_HEIGHT, MAP_WIDTH, 48)
        layout = QHBoxLayout(controls)
        for label, action in (("配置 / 新回合", self.configure), ("重置同 Seed", self.reset),
                              ("保存成绩…", self.save_result)):
            button = QPushButton(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(action)
            layout.addWidget(button)
        self.summary = QLabel()
        layout.addWidget(self.summary, 1)
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.tick()
        self.setFocus()

    def tick(self):
        self.world.advance(time.monotonic())
        self.summary.setText(f"{self.world.cue} · Boss HP {self.world.boss_hp} · CD 拒绝 {len(self.world.cooldown_violations)}")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_trial(painter, self.world)
        painter.end()

    def keyPressEvent(self, event):
        key = window_key(event)
        if key:
            self.world.key(key, True, time.monotonic())
            self.update()

    def keyReleaseEvent(self, event):
        key = window_key(event)
        if key:
            self.world.key(key, False, time.monotonic())

    def focusOutEvent(self, event):
        self.world.focus_lost(time.monotonic())
        super().focusOutEvent(event)

    def reset(self):
        world = self.world
        self.world = BossTrial(seed=world.seed, boss_hp=world.max_hp, speed=world.speed_x,
                               skills=world.skills, now=time.monotonic())
        self.setFocus()
        self.tick()

    def configure(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Boss Trial 配置")
        form = QFormLayout(dialog)

        def spin(value, lower, upper):
            field = QSpinBox()
            field.setRange(lower, upper)
            field.setValue(value)
            return field

        world = self.world
        seed = spin(world.seed, 0, 2_147_483_647)
        hp = spin(world.max_hp, 1, 100_000)
        speed = spin(world.speed_x, 50, 1500)
        form.addRow("随机 Seed", seed)
        form.addRow("Boss HP", hp)
        presets = QHBoxLayout()
        for name, value in HP_PRESETS.items():
            button = QPushButton(name)
            button.clicked.connect(lambda checked, amount=value: hp.setValue(amount))
            presets.addWidget(button)
        form.addRow("血量预设", presets)
        form.addRow("移速 px/s", speed)
        form.addRow(QLabel("配套蓝图按默认 340 px/s 配置路线。"))
        grid = QGridLayout()
        for col, legend in enumerate(("按键", "伤害", "冷却 ms", "效果 ms")):
            grid.addWidget(QLabel(legend), 0, col)
        fields = {}
        for row, (key, skill) in enumerate(world.skills.items(), start=1):
            fields[key] = [spin(skill.damage, 1, 100_000), spin(skill.cooldown_ms, 1, 120_000),
                           spin(skill.effect_ms, 1, 30_000)]
            grid.addWidget(QLabel(key), row, 0)
            for col, field in enumerate(fields[key], start=1):
                grid.addWidget(field, row, col)
        form.addRow(grid)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("开始新回合")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.world = BossTrial(seed=seed.value(), boss_hp=hp.value(), speed=speed.value(),
                                   skills={key: Skill(*(field.value() for field in row)) for key, row in fields.items()},
                                   now=time.monotonic())
            self.tick()
        self.setFocus()

    def save_result(self):
        default_path = self.report_path or Path("runs/boss-trial") / f"boss-trial-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
        default_path.parent.mkdir(parents=True, exist_ok=True)
        selected, _ = QFileDialog.getSaveFileName(self, "保存独立成绩", str(default_path.resolve()), "JSON (*.json)")
        if selected:
            self.world.advance(time.monotonic())
            write_external_report(selected, self.world.report())
            self.summary.setToolTip(selected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Initial path offered by Save Result")
    args = parser.parse_args(argv)
    app = QApplication([])
    world = BossTrial(seed=2831, boss_hp=HP_PRESETS["标准"], speed=DEFAULT_SPEED,
                      skills=DEFAULT_SKILLS, now=time.monotonic())
    window = BossTrialWindow(world, args.report)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
