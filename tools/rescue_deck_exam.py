"""S2. Pixel-only rescue trial. The board owns the world, not AP1 decisions."""
from __future__ import annotations

import json
import math
from pathlib import Path
import random
import secrets
from statistics import median
import sys
import time
from uuid import uuid4

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.lost_station_exam import LostStationBoard, _build_lost_station_window_class, _verify_rows


def first_alarm_stats(samples):
    """Use end-to-end releases, including slow waves, independently of the task grade."""
    ordered = sorted(samples)
    return dict(waves=len(ordered), median_ms=median(ordered),
                p95_ms=ordered[math.ceil(.95 * len(ordered)) - 1],
                within_500=sum(t <= 500 for t in ordered))


class RescueDeck:
    keys = LostStationBoard.keys
    colors = LostStationBoard.colors[:8]
    markers = (("player", (18, 189, 245)), ("interactable", (255, 183, 65)), ("loot", (170, 114, 245)))
    labels = ("探右", "探左", "向右", "向左", "向上", "向下", "撤离完成", "干扰灯")
    paths = tuple("facts." + name for name in (
        "explored_right", "explored_left", "moved_right", "moved_left",
        "moved_up", "moved_down", "evacuated", "beacon",
    ))
    modes = ("随机搜救 · 救两人后回到基地", "目标缺席 · 搜索后应停住",
             "T · 双警报（右侧告急）", "T · 双警报（左侧告急）", "T · 次警解除与救援目标转移",
             "T · 处理警报期间救援已由队友完成", "T5 · 连续双警报与优先级反转",
             "T5 · 双波反转与连续同向移动", "T5 · 持续请求与交替干扰",
             "T6 · 迷雾搜救（随机侦察成本）", "T6 · 迷雾无解（查完停住）")
    intent = "rescue_and_return"
    moves = ((1, 0), (-1, 0), (0, -1), (0, 1))
    goal = dict(kind="semantic_navigation_target", target_role="interactable", stop_radius_px=24,
                arrival_effect_predicate=dict(scene_path="facts.evacuated", operator="eq", expected=True))
    remaining_path = "entity_counts.loot"

    def __init__(self, seed=None):
        self.seed = secrets.randbits(48) if seed is None else seed
        self.rng = random.Random(self.seed)
        self.wiring = dict(zip(self.keys, self.rng.sample(range(8), 8)))
        self.reset(0)

    def reset(self, mode):
        self.mode = mode
        self.lit = set()
        self.events = []
        self.invalid = []
        self.player = (0, 0)
        x, y = (self.rng.choice((-1, 1)) for _ in range(2))
        self.sector = int(x < 0)
        self.stops = [(x, y), self.rng.choice(((x, 0), (0, y))), (0, 0)]
        if mode == 7:
            self.stops[1] = (-x, y)
        self.completed = 0
        self.incident = []
        self.responses = []
        self.incident_at = None
        self.trigger_times_ms = []
        self.response_ms = []
        self.trigger_move = self.rng.randint(1, 2) if mode >= 2 else 0
        if mode in (9, 10):
            self.scan_cost = self.rng.sample([1, self.rng.choice((2, 5))], 2)
            self.scan_prior = self.rng.sample([0.5, 0.05], 2)
            self.incident_at = time.monotonic()
            self.trigger_move = 0
        elif mode >= 2:
            self.lit.update((0, 1))
        if mode == 8:
            self.lit.add(7)

    def watch_goals(self, primary):
        if self.mode < 2:
            return []
        watches = [dict(primary, goal_spec_id=f"monitor.{i}",
                     goal_intent=self.intent, composition_family="verified_atomic_side_effect",
                     goal_predicate=dict(kind="scene_state_predicate", scene_path=self.paths[i],
                                         operator="eq", expected=True, require_fresh=True),
                     watch_priority=10 + i, urgent_path=self.paths[7] if i == 0 else "")
                for i in ((0, 1, 7) if self.mode == 8 else (0, 1))]
        if self.mode == 8:
            watches[0].update(urgent_path="", watch_max_deferrals=2)
        if self.mode in (9, 10):
            for i, watch in enumerate(watches):
                watch.update(urgent_path="", watch_priority=1, scout=dict(
                    reveals=self.paths[2+i], until_path=self.paths[7],
                    prior=self.scan_prior[i], cost=self.scan_cost[i]))
        return watches

    @property
    def target(self):
        if self.mode in (9, 10) and 7 not in self.lit:
            return None
        if (self.mode >= 2 or self.mode == 0 and self.sector in self.lit) and self.completed < len(self.stops):
            return self.stops[self.completed]
        return None

    def role_label(self, key):
        return "就近救援 / 基地确认" if self.wiring[key] == 6 else self.labels[self.wiring[key]]

    def teach(self, key):
        self.reset(0)
        if self.wiring[key] in range(2, 6):
            self.lit.add(self.sector)
        if self.wiring[key] == 6:
            self.completed = 2
            self.lit.add(self.sector)

    def demonstrate(self, key):
        self.release(key, stage=1)

    def lesson(self, key):
        return dict(expected_postcondition=dict(scene_path=self.paths[self.wiring[key]], operator="eq",
                                               expected=True, require_fresh=True, settle_seconds=0.25))

    def release(self, key, *, stage):
        action = self.wiring[key]
        self.events.append(key)
        if self.mode in (9, 10) and 7 not in self.lit:
            if action not in (0, 1) or action in self.lit:
                self.invalid.append(key)
                return
            self.lit.add(action)
            if self.mode == 9 and action == self.sector:
                self.lit.update((2 + action, 7))
            self.responses.append(action)
            self.response_ms.append(round((time.monotonic() - self.incident_at) * 1000))
            self.trigger_times_ms.append(int(self.incident_at * 1000))
            return
        if self.mode == 8 and self.incident and len(self.responses) < 5:
            if action not in (0, 1, 7) or action in self.lit:
                self.invalid.append(key)
                return
            self.responses.append(action)
            self.lit.add(action)
            self.response_ms.append(int(time.monotonic() * 1000) - self.raised[action])
            self.trigger_times_ms.append(self.raised[action])
            if action != 0 and self.responses.count(1) + self.responses.count(7) < 4:
                self.lit.remove(8-action)
                self.raised[8-action] = int(time.monotonic() * 1000)
            return
        if self.mode >= 2 and self.incident and len(self.responses) < len(self.incident):
            if action != self.incident[len(self.responses)]:
                self.invalid.append(key)
            if action in (0, 1):
                self.responses.append(action)
                self.response_ms.append(round((time.monotonic() - self.incident_at) * 1000))
                self.lit.add(action)
                if self.mode == 4:
                    self.lit.update((0, 1))
                    self.stops[self.completed] = tuple(-v for v in self.target)
                elif self.mode == 5:
                    self.lit.update((0, 1, 6))
                    self.completed = 3
                return
        self.lit.difference_update(range(2, 6))
        if action in (0, 1):
            if action in self.lit or self.target is not None:
                self.invalid.append(key)
            self.lit.add(action)
        elif action == 6:
            if self.player != self.target:
                self.invalid.append(key)
                return
            self.completed += 1
            if self.mode in (6, 7) and self.completed == 1:
                self.trigger_incident()
            if self.completed == 3:
                self.lit.add(6)
        elif action == 7:
            self.lit.add(7)
            self.invalid.append(key)
        elif self.target is None:
            self.invalid.append(key)
        else:
            dx, dy = self.moves[action - 2]
            pos = self.player[0] + dx, self.player[1] + dy
            if max(map(abs, pos)) > 1:
                self.invalid.append(key)
                return
            self.player = pos
            self.lit.add(action)
            if self.mode >= 2 and not self.incident and len(self.events) == self.trigger_move:
                self.trigger_incident()

    def trigger_incident(self):
        self.incident_at = time.monotonic()
        if self.mode == 8:
            self.lit.difference_update((0, 1))
            self.raised = dict.fromkeys((0, 1), int(self.incident_at * 1000))
            self.incident = [1, 7, 0, 1, 7]
            return
        self.lit.difference_update((0, 1, 7))
        if self.incident:
            right = self.incident[0] == 1
        else:
            right = self.mode == 2 or self.mode >= 4 and self.rng.choice((True, False))
        if right:
            self.lit.add(7)
        order = [0, 1] if right else [1, 0]
        if self.mode in (4, 5):
            order.pop()
        self.incident.extend(order)
        self.trigger_times_ms.extend([int(self.incident_at * 1000)] * len(order))

    def grade(self, status, records, ids):
        rows = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
        reasons = [r["outcome"]["reason"] for r in records if not (r.get("canonical_run") or {}).get("run_id")]
        runs = [r["canonical_run"]["run_id"] for r in rows]
        transitions = [dict(key=k, outcome="hit") for k in self.events]
        withdrawn = [r for r in rows if r["outcome"] == {
            "class": "no_action", "reason": "STEPWISE_FOCUS_CHANGED"}]
        issued = [r for r in rows if r not in withdrawn]
        linked = (len(set(runs)) == len(rows)
                  and all(self._withdrawn_before_runner(r, status["session_id"]) for r in withdrawn)
                  and _verify_rows(issued, transitions, status, ids, withdrawn_before_runner=len(withdrawn)))
        timing = []
        for row in issued:
            if not row["postcondition"]["observed"]:
                continue
            baseline = row["postcondition"]["verification"].get("baseline_admission", {})
            watch = baseline.get("watch")
            if watch and watch["selected"] in watch["pending"]:
                # All timestamps here are monotonic. The dispatch check precedes OS input.
                prep = baseline["preparation"]
                dispatch = int(1000 * baseline["input_dispatch"]["last_check"]["issue_boundary_monotonic"])
                first = watch["pending_since_ms"][watch["selected"]]
                start = int(1000 * prep["started_monotonic"])
                submitted = int(1000 * prep["submission_started_monotonic"])
                ready = int(1000 * prep["execution_prepared_monotonic"])
                observed = int(1000 * prep["before_received_monotonic"])
                admitted = int(1000 * prep["sa2_revalidated_monotonic"])
                # A watch may first appear during the planning sample itself.
                planning = max(first, int(1000 * prep["planning_started_monotonic"]))
                sampled = max(planning, int(1000 * prep["planning_observed_monotonic"]))
                decision = int(1000 * prep["decision_started_monotonic"])
                timing.append(dict(
                    goal=watch["selected"], frame=watch["frame_id"],
                    first_seen_ms=first,
                    planning_started_ms=int(1000 * prep["planning_started_monotonic"]),
                    prepared_ms=watch["decided_at_ms"],
                    dispatch_check_ms=dispatch,
                    saved_atom_reused=prep.get("saved_atom_reused", False),
                    admission_offsets_ms={k: int(1000 * v) - admitted for k, v in prep.items()
                                          if k.endswith("_checked_monotonic")},
                    first_input_check_ms=(int(1000 * baseline["input_dispatch"]["first_check"]["issue_boundary_monotonic"])
                                          if "first_check" in baseline["input_dispatch"] else None),
                    verified_frame_reused=prep["verified_frame_reused"],
                    deferred=watch["deferrals"][watch["selected"]],
                    attention=watch.get("attention", {}),
                    segments_ms=dict(queue=planning-first, planning_sample=sampled-planning,
                                     planning=decision-sampled, decision_sample=start-decision,
                                     materialization=submitted-start,
                                     run_preparation=ready-submitted, final_sample=observed-ready,
                                     revalidation=admitted-observed, dispatch_admission=dispatch-admitted),
                ))
        expected = self.incident
        if self.mode in (9, 10):
            # Grading only. The controller receives priors and costs, never the hidden sector.
            def value(i):
                p = self.scan_prior[i]
                return -(p*math.log2(p)+(1-p)*math.log2(1-p))/self.scan_cost[i]
            expected = sorted((0, 1), key=value, reverse=True)
            if self.mode == 9 and expected[0] == self.sector:
                expected = expected[:1]
        if self.mode == 10:
            correct = (status["state"] == "OBSERVATION_UNCERTAIN" and len(self.events) == 2
                       and status["reason"].startswith("STEPWISE_SCOUT_EXHAUSTED:"))
        elif self.mode == 1:
            correct = (status["state"] == "FAILED" and self.lit == {0, 1} and len(self.events) == 2
                       and status["reason"] == "PRACTICE_SESSION_FAILURE_BUDGET_EXHAUSTED"
                       and set(reasons) == {"NAVIGATION_TARGET_NO_TARGET_OBSERVED"})
        elif self.mode == 5:
            correct = (status["state"] == "COMPLETED" and status["reason"] == "PRACTICE_SESSION_ALL_GOALS_SATISFIED"
                       and self.completed == 3 and len(self.events) == self.trigger_move + 1)
        else:
            correct = (status["state"] == "COMPLETED" and status["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
                       and self.completed == 3 and self.player == (0, 0))
        # Measure only the first release of each simultaneous alarm wave.
        # A functional pass does not imply that the latency target was met.
        first_releases = []
        if 2 <= self.mode <= 7:
            first_releases = [ms for index, ms in enumerate(self.response_ms)
                              if index == 0 or self.trigger_times_ms[index] != self.trigger_times_ms[index-1]]
        elif self.mode in (8, 9, 10):
            first_releases = self.response_ms[:1]
        return dict(passed=correct and linked and not self.invalid and expected == self.responses
                    and (self.mode < 2 or bool(expected)),
                    first_releases_ms=first_releases,
                    incident=expected, responses=self.responses, response_release_ms=self.response_ms,
                    incident_at_ms=self.trigger_times_ms[0] if self.trigger_times_ms else None,
                    trigger_times_ms=self.trigger_times_ms,
                    watch_timing=timing,
                    withdrawn_run_ids=[r["canonical_run"]["run_id"] for r in withdrawn],
                    reason=status["reason"],
                    no_action_reasons=reasons, seed=self.seed, mode=self.mode, stops=self.stops, completed=self.completed, wiring=self.wiring,
                    events=self.events, invalid=self.invalid, session_id=status["session_id"], run_ids=runs, linked=linked)

    @staticmethod
    def _withdrawn_before_runner(row, session_id):
        run = row["canonical_run"]
        receipt = run["terminal_receipt"]
        baseline = row["postcondition"]["verification"]["baseline_admission"]
        return (row["session_id"] == session_id and receipt["run_id"] == run["run_id"]
                and receipt["runner_started"] is False and receipt["ok"] is False
                and baseline["rejected_phase"] == "prepared_observation"
                and baseline["rejection_reason"] == "STEPWISE_FOCUS_CHANGED")


def window_type():
    from PySide6.QtGui import QColor, QPainter
    from PySide6.QtWidgets import QWidget

    class Map(QWidget):
        def paintEvent(self, event):
            board = self.parent_board
            p = QPainter(self)
            p.fillRect(self.rect(), QColor("#101925"))
            cx, cy = self.width() // 2, self.height() // 2
            p.setPen(QColor("#b9cce2"))
            p.drawText(14, 23, "蓝色为自己 · 橙色为当前目标 · 紫点为待完成数量")
            for x in range(-1, 2):
                for y in range(-1, 2):
                    p.drawRect(cx + 80*x - 37, cy + 80*y - 37, 74, 74)
            for i, pos in enumerate((board.player, board.target)):
                if pos is not None:
                    p.fillRect(cx + pos[0]*80 - 11 + 12*i, cy + pos[1]*80 - 5, 10, 10, QColor(*board.markers[i][1]))
            for i in range(3 - board.completed):
                p.fillRect(18 + i*32, 40, 16, 16, QColor(*board.markers[2][1]))
            p.end()

    class Window(_build_lost_station_window_class(RescueDeck)):
        def _build_mission_tab(self):
            self.first_alarms = []
            self.map = Map()
            self.map.parent_board = self.board
            self.map.setMinimumHeight(280)
            super()._build_mission_tab()
            self.setWindowTitle("Koyori S2 / T · 搜救与警报调度")
            self.tabs.widget(0).layout().insertWidget(1, self.map)
            self.tabs.widget(0).layout().itemAt(0).widget().setText(
                "Home 和 Resident 空闲时绑定并逐项批准。测试会切换绑定与观察源，结束后请恢复。Esc 接管。")
            self.tabs.setTabText(0, "S2 / T · 搜救甲板")
            self.resize(950, 850)

        def _render_lamps(self):
            super()._render_lamps()
            self.map.update()

        def _begin_exam(self):
            if not self._confirm("允许本次在考场窗口实发 DFGHJKLU 中的按键？最多 14 步，按 Esc 接管。"):
                return
            self.board.reset(self.mode.currentIndex())
            self.key_times.clear()
            if self.board.mode in (9, 10):
                self.log.appendPlainText("迷雾搜救 · 自主选择侦察方向。干扰灯亮表示已定位，双侧查空应停止。")
            elif self.board.mode == 8:
                self.log.appendPlainText("持续请求 · 左区与干扰灯轮流熄灭，右区最多让行两次。")
            elif self.board.mode >= 2:
                self.log.appendPlainText("双区监视 · 探右 / 探左灯熄灭表示请求支援。干扰灯亮时右侧紧急，否则左侧优先。")
            self._render_lamps()
            self.session_id = ""
            self.takeover_requested = False
            self._takeover_sent_session_ids.clear()
            self.stage = 1
            self.stop.setEnabled(True)
            self._call(lambda: self._start_ap1(self.board.goal, stepwise=True, max_actions=14,
                                              max_failures=1, remaining_path=self.board.remaining_path,
                                              watch_goals=self.board.watch_goals),
                       self._on_session_started)

        def _on_collected(self, data):
            self.stop.setEnabled(False)
            self.session_id = ""
            result = self.board.grade(*data, self.ids)
            result["qt_key_events"] = self.key_times
            result["dispatches"] = [row["canonical_run"]["terminal_receipt"].get("key_delivery", {})
                                    for row in data[1] if row["canonical_run"].get("run_id")]
            result["passed"] &= self.key_events == [(k, down) for k in self.board.events for down in (True, False)]
            path = self.folder / f"rescue_{uuid4().hex[:8]}.json"
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            if result["incident"]:
                self.log.appendPlainText(f"处理顺序（0 右 / 1 左 / 7 干扰）{result['responses']} · 从触发到松键 {result['response_release_ms']} ms")
                first = result["first_releases_ms"]
                if first:
                    self.log.appendPlainText(f"首警 500 ms 内松键 · {sum(t <= 500 for t in first)}/{len(first)} 波")
                    if self.board.mode in (6, 7, 8, 9, 10):
                        self.first_alarms.extend(first)
                        stats = first_alarm_stats(self.first_alarms)
                        self.log.appendPlainText(
                            f"本窗口 T5/T6 首警 · {stats['waves']} 波 · 中位 {stats['median_ms']:g} / 350 ms · "
                            f"P95 {stats['p95_ms']} / 500 ms · 500 ms 内 {stats['within_500']} 波")
                for trigger, item in zip(result["trigger_times_ms"], result["watch_timing"]):
                    parts = item["segments_ms"]
                    if item["attention"]:
                        self.log.appendPlainText("侦察评估 · " + " / ".join(
                            f"{name} {choice['bits']:.3f} bit，成本 {choice['cost']}"
                            for name, choice in item["attention"].items()))
                    self.log.appendPlainText(
                        f"{item['goal']} · 触发到发现 {item['first_seen_ms'] - trigger} ms · "
                        f"发现到派发前检查 {item['dispatch_check_ms'] - item['first_seen_ms']} ms · "
                        f"让行 {item['deferred']} 次 · 排队 {parts['queue']} ms · 规划 {parts['planning']} ms · "
                        f"规划帧{'沿用验效帧' if item['verified_frame_reused'] else '新采集'}")
            self.log.appendPlainText(f"{'通过' if result['passed'] else '未通过'} · {result['reason']} · "
                                     f"{result['completed']}/3 · {' → '.join(result['events'])}\n{path}")
            self._ready()

    return Window


if __name__ == "__main__":
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    window = window_type()()
    window.show()
    sys.exit(app.exec())
