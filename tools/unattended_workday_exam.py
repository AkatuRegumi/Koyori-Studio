"""Synthetic workday desktop. The surface and its scorer know nothing about the planner."""
from __future__ import annotations

from contextlib import contextmanager
import random
import time

import numpy as np


class WorkdayDesktop:
    """A document desk with keyboard shortcuts and RGB status indicators."""
    labels = {
        "sorted": "整理资料", "preview": "生成预览", "checked": "检查结果",
        "sent": "提交正本", "archived": "归档回执", "popup_closed": "关闭弹窗",
        "copy": "提交副本",
    }
    dependencies = {
        "preview": ("sorted",), "checked": ("preview",),
        "sent": ("checked", "preview", "popup_closed"), "archived": ("sent",),
    }

    def __init__(self, seed=42):
        self.seed = seed
        self.rng = random.Random(seed)
        self.labels = {**self.labels, **{f"filter_{i:02}": f"设置筛选器 {i}" for i in range(16)}}
        keys = self.rng.sample("bcdefghijklmnopqrstuvwxyz", len(self.labels))
        self.shortcuts = dict(zip(self.labels, keys))
        self.history = []
        self.interventions = []
        self.human_time = 0.0
        self.reset()

    def reset(self, lesson=None):
        self.lesson = lesson
        self.lights = set(self.dependencies.get(lesson, ()))
        if not lesson:
            self.lights.add("popup_closed")
        self.pending = 0
        self.blind = self.regressed = False
        self.mistakes = 0
        self.history.clear()
        self.start = time.perf_counter()

    @contextmanager
    def operate(self, reason):
        start = time.perf_counter()
        yield
        self.interventions.append(reason)
        self.human_time += time.perf_counter() - start

    def receive(self, key):
        slot = next(name for name, char in self.shortcuts.items() if key == char)
        self.history.append(slot)
        if slot in self.lights or not set(self.dependencies.get(slot, ())) <= self.lights:
            self.mistakes += 1
            return
        if not self.lesson and (slot == "copy" or slot.startswith("filter_")):
            self.mistakes += 1
        if not self.lesson and slot == "preview":
            self.pending = self.rng.randint(1, 2)
            return
        self.lights.add(slot)
        if not self.lesson and slot == "checked" and not self.regressed:
            self.regressed = True
            self.lights.discard("popup_closed")
            self.lights.discard("preview")
        if not self.lesson and slot == "sent":
            self.blind = True

    def frame(self):
        # A transient overlay covers the submission indicator. The other lamps remain visible.
        image = np.zeros((20, len(self.labels) * 20, 3), dtype=np.uint8)
        for col, name in enumerate(self.labels):
            color = (20, 220, 90) if name in self.lights else (217, 66, 78)
            if self.blind and name == "sent":
                color = (120, 120, 120)
            image[3:17, col * 20 + 3:col * 20 + 17] = color
        if self.pending:
            self.pending -= 1
            if not self.pending:
                self.lights.add("preview")
        return image

    def score(self, *, releases, verified):
        return dict(human_interventions=len(self.interventions), interventions=self.interventions,
                    human_active_time_s=round(self.human_time, 4),
                    total_time_s=round(time.perf_counter() - self.start, 4),
                    actions=self.history, duplicate_or_wrong_actions=self.mistakes,
                    terminal_input_release_confirmed=bool(releases) and all(v is True for v in releases),
                    all_subtasks_verified=verified and set(self.labels).difference(
                        {"copy"}, {k for k in self.labels if k.startswith("filter_")}) <= self.lights)


def observe_lamps(frame, labels):
    facts = {}
    for col, name in enumerate(labels):
        r, g, _ = frame[10, col * 20 + 10]
        if r != g:
            facts[name] = {"active": bool(g > r)}
    return facts
