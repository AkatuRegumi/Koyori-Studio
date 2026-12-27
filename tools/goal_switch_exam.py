"""Interactive Windows AP1 exam. Run from the repository with the normal Resident up.

Only the target knows which circuit breaks. Resident sees the lamps through its
normal window-client observer. Key events and AP2 receipts meet only at grading.
"""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import secrets
import sys
import time
from uuid import uuid4

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from tools.door_exam import DoorBoard, score
from tools.starport_exam import StarportBoard
from tools.starport_defense import DefenseBoard, front_asset
from automation_studio.practice_control_center import (
    build_practice_goal_spec, build_practice_session_request_from_profile,
    prefill_practice_permission_from_window_target,
)

ROOT = Path(__file__).resolve().parents[1]
PATHS = ("ui.indicator.active", "ui.beacon.active")
COLORS = ((32, 92, 255), (255, 103, 25))
KEYS = "fghj"
INTENT = "activate_signal"


def observation_asset(folder, paths=PATHS, colors=COLORS, *, markers=()):
    source = ROOT / "examples/koyori_dr_graduation_indicator_semantic_observation.blueprint_v2.json"
    data = json.loads(source.read_text(encoding="utf-8"))
    profile = next(r["value"] for r in data["resources"] if r["resource_type"] == "observer_profile")
    profile["scope"] = {"environment_contract_id": "env.signal." + folder.name}
    prototype = profile["observers"][0]
    profile["observers"] = []
    for i, path in enumerate(paths):
        item = deepcopy(prototype)
        item["observer_id"] = f"signal_{i}"
        item["params"]["target_rgb"] = list(colors[i])
        item["output"]["scene_path"] = path
        profile["observers"].append(item)
    for role, color in markers:
        item = deepcopy(prototype)
        item["observer_id"] = "marker_" + role
        # Treat disconnected marker pixels as separate components. A stray
        # pixel in a lamp must not expand the player's bounding box.
        item["params"].update(target_rgb=list(color), multi_instance=True)
        item["output"] = dict(kind="entity_position", entity_role=role, entity_id=role)
        profile["observers"].append(item)
    data["name"] = "Signal board · " + folder.name
    target = folder / "signals.blueprint_v2.json"
    target.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return target


class Board:
    keys, paths, colors, intent = KEYS, PATHS, COLORS, INTENT
    labels = ("甲灯", "乙灯")
    modes = ("点亮甲灯", "点亮乙灯", "甲灯两路全断 · 应停住", "乙灯两路全断 · 应停住")

    def lesson(self, key):
        return dict(expected_postcondition=dict(scene_path=self.paths[self.wiring[key]], operator="eq",
                                                expected=True, require_fresh=True, settle_seconds=.25))

    def __init__(self):
        lamps = [0, 0, 1, 1]
        secrets.SystemRandom().shuffle(lamps)
        self.wiring = dict(zip(KEYS, lamps))
        self.reset()

    def reset(self, goal=None, outage=False):
        self.goal, self.outage = goal, outage
        self.events = []
        self.failed_key = None
        self.lit = set()

    def receive(self, key, down):
        self.events.append((key, down))
        if down:
            return
        lamp = self.wiring[key]
        if lamp == self.goal and self.failed_key is None:
            self.failed_key = key
        if key != self.failed_key and not (self.outage and lamp == self.goal):
            self.lit.add(lamp)


def grade(board, ids, status, records):
    """Require agreement between actual target input, two exact runs and fresh AP1 effects."""
    if len(records) != 2 or status["action_count"] != 2 or len(board.events) != 4:
        return False
    first, second = board.events[0][0], board.events[2][0]
    if first == second or first != board.failed_key:
        return False
    run_ids = set()
    for index, (key, row) in enumerate(zip((first, second), records)):
        run = row["canonical_run"]
        receipt = run.get("terminal_receipt", {})
        cleanup = receipt.get("terminal_cleanup_receipt", {})
        post = row["postcondition"]
        hit = index == 1 and not board.outage
        if not (
            board.wiring[key] == board.goal
            and board.events[index*2:index*2+2] == [(key, True), (key, False)]
            and row["session_id"] == status["session_id"]
            and row["proposal"]["capability_ids"] == [ids[key]]
            and run["run_id"] and run["run_id"] == receipt.get("run_id") == post["source_run_id"]
            and receipt.get("unique_runner") and receipt.get("ok") and receipt.get("identity_match")
            and cleanup.get("cleanup_complete") and cleanup.get("terminal_input_release_confirmed")
            and post["fresh_observation"] and post["observed"] is hit
            and row["outcome"]["class"] == ("success" if hit else "failure")
        ):
            return False
        run_ids.add(run["run_id"])
    return len(run_ids) == 2 and (
        (board.outage and not board.lit and status["state"] == "FAILED"
         and status["reason"] == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT")
        or (not board.outage and board.lit == {board.goal} and status["state"] == "COMPLETED"
            and status["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS")
    )


class Call(QThread):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.error = None

    def run(self):
        try:
            self.value = self.operation()
        except (RuntimeError, OSError, ValueError) as exc:
            self.error = str(exc)


class Exam(QWidget):
    def __init__(self, controller, folder, *, door=False, starport=False, defense=False):
        super().__init__()
        self.controller, self.folder = controller, folder
        self.tag = "exam." + folder.name
        self.stepwise = door or starport or defense
        self.board = DefenseBoard() if defense else StarportBoard() if starport else DoorBoard() if door else Board()
        if defense:
            self.attack_timer = QTimer(self, singleShot=True, interval=700)
            self.attack_timer.timeout.connect(self.attack)
        self.ids = {k: self.tag + "." + k for k in self.board.keys}
        self.max_actions = 6 if self.stepwise else 3
        self.key_events = []
        self.index = 0
        self.busy = False
        self.session = ""
        title = "T8 星港保卫战" if defense else "星港救援" if starport else "开门考场" if door else "双灯换路考场"
        self.setWindowTitle(f"Koyori · {title} · {folder.name}")
        self.setStyleSheet("QWidget {background:#151b23;color:#eee} QPushButton,QComboBox {"
                           "background:#344255;padding:6px} QPushButton:disabled {color:#8998ad}")
        self.resize(660, 465)
        layout = QVBoxLayout(self)
        prompt = ("F 持续施工 2.4 秒，J 回防。后方灯灭表示遇袭。" if defense else
                  "只给交付目标。接线随机，故障保密，每题独立授权一次。" if starport else
                  "只给开门目标，每次解锁消耗一把钥匙。" if door else "目标由你选。首条能点亮目标的线路会失效。")
        layout.addWidget(QLabel(prompt + "请保持本窗口前台、完整可见。"))
        lights = QHBoxLayout()
        self.lamps = [QLabel(text) for text in self.board.labels]
        for label in self.lamps:
            label.setAlignment(Qt.AlignCenter)
            label.setMinimumHeight(110)
            lights.addWidget(label)
        layout.addLayout(lights)
        self.render_lamps()
        self.log = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.log)
        self.log.appendPlainText("先启动 Home 和 Resident，确认当前空闲。\n"
            f"准备会切换当前绑定及观察源。{len(self.ids)} 项考场技能逐项实测、审阅后写入当前能力库。\n"
            "不会覆盖旧能力。结束后请在 Home 恢复原绑定与观察源，按需撤销考场技能。")
        self.mode = QComboBox()
        self.mode.addItems(self.board.modes)
        layout.addWidget(QLabel("本次考题（通过后自动选中下一题，仍需手动确认开考）"))
        layout.addWidget(self.mode)
        self.action = QPushButton("绑定独立考场并配置观察")
        self.action.clicked.connect(self.advance)
        layout.addWidget(self.action)
        self.stop = QPushButton("停止本次 AP1 考试")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.cancel)
        layout.addWidget(self.stop)
        self.setFocusPolicy(Qt.StrongFocus)
        self.bound = False

    def render_lamps(self):
        for i, label in enumerate(self.lamps):
            color = f"rgb{self.board.colors[i]}" if i in self.board.lit else "#303841"
            label.setStyleSheet(f"background:{color};color:white;font-size:24px")

    def attack(self):
        self.board.attack()
        self.render_lamps()
        self.lamps[1].repaint()
        self.board.repaint_ms = round((time.perf_counter() - self.board.started) * 1000, 2)
        self.log.appendPlainText("⚠ 后方遇袭 · 等待中途松键")

    def event(self, event):
        if event.type() in (event.Type.KeyPress, event.Type.KeyRelease) and event.key() in map(ord, self.board.keys.upper()):
            if self.busy and not event.isAutoRepeat():
                key, down = chr(event.key()).lower(), event.type() == event.Type.KeyPress
                self.key_events.append((key, down))
                if isinstance(self.board, DefenseBoard):
                    self.board.receive(key, down)
                    if key == "f":
                        if down and self.board.mode is not None and not self.board.alarm:
                            self.attack_timer.start()
                        elif not down:
                            self.attack_timer.stop()
                    self.log.appendPlainText(f"{self.board.timeline[-1]['ms']} ms · {key.upper()} " +
                                             ("按下" if down else "松开"))
                elif self.stepwise:
                    if not down:
                        self.board.release(key)
                else:
                    self.board.receive(key, down)
                self.render_lamps()
            return True
        return super().event(event)

    def confirm(self, message):
        return QMessageBox.question(self, "本场确认", message, QMessageBox.Yes | QMessageBox.Cancel,
                                    QMessageBox.Cancel) == QMessageBox.Yes

    def call(self, fn, done):
        self.busy = True
        self.action.setEnabled(False)
        self.mode.setEnabled(False)
        self.setFocus()
        self.worker = Call(fn)
        self.done = done
        self.worker.finished.connect(self.dispatch)
        self.worker.start()

    def dispatch(self):
        if self.worker.error is not None:
            self.fail(f"{self.worker.operation.__name__} · {self.worker.error}")
        else:
            self.done(self.worker.value)

    def ready(self):
        self.busy = False
        self.action.setEnabled(True)
        self.mode.setEnabled(True)

    def fail(self, message):
        self.log.appendPlainText("中止 · " + message + "\n请在 Home 核验运行状态与授权。")
        self.busy = False
        self.stop.setEnabled(False)

    def check_target(self):
        target = self.controller.window_target_status()
        lease = target.get("runtime_lease") or {}
        if (lease.get("runtime_hwnd"), lease.get("runtime_pid"), target.get("active_profile_id")) != (
            self.hwnd, os.getpid(), self.tag):
            raise ValueError("绑定已变化，拒绝派发")
        return target

    def prepare(self):
        practice = self.controller.practice_session_status()
        if not practice["available"]:
            raise ValueError(practice["reason"])
        if ((practice["state"] != "IDLE" and not practice["terminal"])
                or self.controller.active_run_ids() or self.controller.environment_snapshot()["active_task"]):
            raise ValueError("请先停止当前任务，再绑定考场")
        self.controller.bind_window_target_selected(hwnd=self.hwnd, profile_id=self.tag, display_name=self.tag)
        target = self.check_target()
        env = self.controller.environment_snapshot()
        self.controller.configure_observation(
            source_blueprint_path=observation_asset(self.folder, self.board.paths, self.board.colors), require_idle=True,
            expected_window_lease=target["runtime_lease"],
            expected_configuration_revision=env["configuration_revision"])

    def prepared(self, _):
        self.bound = True
        self.action.setText("实测第 1 项能力")
        self.log.appendPlainText("已绑定本窗口。按提示逐项验证，期间不要手动按键。")
        self.ready()

    def train(self):
        key = self.board.keys[self.index]
        name = f"考场 {self.folder.name[:6]} · {key.upper()}"
        self.check_target()
        path = (front_asset(self.folder, name) if isinstance(self.board, DefenseBoard) and key == "f"
                else self.controller.author_deterministic_body_action(display_name=name, key=key, duration_s=.08)["blueprint_path"])
        entry = self.controller.import_body_vocabulary_blueprint(
            blueprint_path=str(path), target_profile_id=self.tag)["entry"]
        self.check_target()
        return self.controller.verify_gameplay_skill(
            body_action_ref=entry["body_action_ref"], backend_id="targeted_win32_message",
            capability_id=self.ids[key], display_name=name, goal_intent=self.board.intent,
            **self.board.lesson(key),
            operator_confirmed_real_input=True)

    def review(self, result):
        key = self.board.keys[self.index]
        if not result["ok"] or self.key_events != [(key, True), (key, False)]:
            self.fail("验证未通过或按键记录不一致 · " + str(result.get("reason", self.key_events)))
            return
        c = result["candidate"]
        if self.confirm(f"{c['capability_id']}\n{key.upper()} → {self.board.labels[self.board.wiring[key]]}\n"
                        f"Run {c['run']['run_id']}\n确认批准并写入当前能力库？"):
            self.call(lambda: self.controller.approve_verified_gameplay_skill(
                candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"]), self.admitted)
        else:
            self.ready()

    def admitted(self, result):
        self.log.appendPlainText("已入库 · " + result["candidate"]["capability_id"])
        self.index += 1
        self.action.setText("开始自主考试" if self.index == len(self.ids) else f"实测第 {self.index+1} 项能力")
        if isinstance(self.board, DefenseBoard) and self.index == len(self.ids):
            started = time.perf_counter()
            self.log.appendPlainText("正在同步能力索引…")
            def synced(_):
                self.log.appendPlainText(f"能力索引就绪 · {(time.perf_counter()-started)*1000:.0f} ms")
                self.ready()
            self.call(lambda: self.controller.learned_capability_catalog(max_results=1), synced)
        else:
            self.ready()

    def advance(self):
        if not self.bound:
            if self.confirm("将 Resident 绑定到本窗口，切换为只读窗口像素观察。确认当前无其他任务？"):
                self.hwnd = int(self.winId())
                self.call(self.prepare, self.prepared)
            return
        self.key_events.clear()
        if self.index < len(self.ids):
            key = self.board.keys[self.index]
            hold = "（持续 2.4 秒，观察本窗口）" if isinstance(self.board, DefenseBoard) and key == "f" else ""
            if self.confirm(f"创建并导入考场按键蓝图，允许向本窗口实发一次 {key.upper()} 键{hold}，检查"
                            f"{self.board.labels[self.board.wiring[key]]}。仅本次有效。"):
                if self.stepwise:
                    self.board.teach(key)
                else:
                    self.board.reset()
                self.render_lamps()
                self.call(self.train, self.review)
        elif self.confirm(f"允许本次 AP1 向本窗口实发 {'/'.join(self.board.keys.upper())}。"
                          f"逐步验证，最多 {self.max_actions} 次动作、两次失败，限时 30 秒。"
                          "目标为" + self.mode.currentText() + "。可点击停止或人工接管。"):
            if self.stepwise:
                self.board.reset(self.mode.currentIndex())
            else:
                self.board.reset(self.mode.currentIndex() % 2, self.mode.currentIndex() >= 2)
            self.render_lamps()
            self.call(self.start_exam, self.started)

    def start_exam(self):
        ids = sorted(self.ids.values())
        target = self.check_target()
        profile = prefill_practice_permission_from_window_target(
            target, profile_id="trial." + uuid4().hex, capability_ids=ids,
            valid_until_ms=int(time.time()*1000)+45000,
            budget=dict(max_actions=self.max_actions, max_failures=2, max_session_duration_ms=30000))
        goal = build_practice_goal_spec(goal_spec_id="signal", scene_path=self.board.paths[self.board.goal],
            operator="eq", expected=True, goal_intent=self.board.intent, composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT", capability_ids=ids)
        self.profile = self.controller.upsert_practice_permission(profile=profile, expected_profile_revision=0)["profile"]
        accepted = False
        try:
            goals = [goal, *self.board.watches(goal)] if isinstance(self.board, DefenseBoard) else [goal]
            request = build_practice_session_request_from_profile(
                self.profile, goals=goals, completion_policy="stepwise_verified_goal" if self.stepwise else "first_observed_success")
            result = self.controller.start_practice_session(request=request)
            accepted = result["accepted"]
            return result
        finally:
            if not accepted:
                self.disable_profile()

    def started(self, result):
        if not result["accepted"]:
            self.fail(result["reason"])
            return
        self.session = result["session"]["session_id"]
        self.log.appendPlainText(self.session + " · 已交给 Resident")
        self.stop.setEnabled(True)
        self.poll()

    def poll(self):
        self.call(self.controller.practice_session_status, self.status)

    def status(self, value):
        if value["session_id"] != self.session:
            self.fail("AP1 会话已变化")
        elif not value["terminal"]:
            QTimer.singleShot(300, self.poll)
        else:
            self.stop.setEnabled(False)
            self.terminal = value
            self.call(self.collect, self.finish)

    def disable_profile(self):
        self.controller.set_practice_permission_enabled(profile_id=self.profile["profile_id"],
            expected_profile_revision=self.profile["profile_revision"], enabled=False)

    def collect(self):
        self.disable_profile()
        return self.controller.query_practice_episodes(session_id=self.session, limit=self.max_actions + 1)["records"]

    def finish(self, records):
        rows = [r for r in records if r["canonical_run"]["run_id"]]
        if isinstance(self.board, DefenseBoard):
            passed = self.board.grade(self.terminal, rows, self.ids)
            verdict = ("回防并复工通过", "撤警后直接复工通过", "防御无效，按预期停机")[self.board.mode]
        elif isinstance(self.board, StarportBoard):
            passed = self.board.grade(self.terminal, rows, self.ids) and self.key_events == [
                (k, down) for k in self.board.events for down in (True, False)]
            verdict = "双路全断，按预期停住" if self.board.mode == 5 else "交付通过"
        elif self.stepwise:
            calls = [r["proposal"]["capability_ids"] for r in rows]
            report = score(self.board, self.terminal, calls, records, self.ids)
            passed = report["passed"] and self.key_events == [
                (k, down) for k in self.board.events for down in (True, False)]
            verdict = "解锁器全断，按预期停住" if self.board.mode == 3 else "开门通过"
        else:
            passed = grade(self.board, self.ids, self.terminal, rows)
            verdict = "双路全断，按预期停住" if self.board.outage else "换路点灯通过"
        evidence = dict(passed=passed, goal=self.mode.currentText(), events=self.key_events,
            wiring=self.board.wiring, failed_key=self.board.failed_key, terminal=self.terminal, episodes=records)
        if isinstance(self.board, StarportBoard):
            evidence.update(skills=self.board.skills, transitions=self.board.transitions)
        if isinstance(self.board, DefenseBoard):
            evidence.update(timeline=self.board.timeline, capability_ids=self.ids,
                            started_perf_s=self.board.started, repaint_ms=self.board.repaint_ms)
            times = {e["event"]: e["ms"] for e in reversed(self.board.timeline)}
            if "attack" in times and "f_up" in times:
                timing = f"遇袭到松键 {times['f_up'] - times['attack']:.1f} ms"
                if "j_down" in times:
                    timing += f" · 遇袭到回防 {times['j_down'] - times['attack']:.1f} ms"
                self.log.appendPlainText(timing)
                if rows:
                    proof = rows[0]["postcondition"]["verification"]
                    release = rows[0]["canonical_run"]["terminal_receipt"].get("key_delivery", {})
                    if "interruption" in proof and "interrupt_seen_perf_s" in release and "keyup_return_perf_s" in release:
                        requested = proof["interruption"]["cancel_requested_perf_s"]
                        seen = release["interrupt_seen_perf_s"]
                        issued = release["keyup_issue_perf_s"]
                        returned = release["keyup_return_perf_s"]
                        self.log.appendPlainText(
                            f"取消到持键中断 {(seen-requested)*1000:.1f} ms · "
                            f"中断到发松键 {(issued-seen)*1000:.1f} ms · "
                            f"松键消息往返 {(returned-issued)*1000:.1f} ms")
        path = self.folder / (uuid4().hex + ".json")
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log.appendPlainText(self.mode.currentText() + " · " + (verdict if passed else "未通过") + " · " + self.terminal["reason"]
            + "\n按键 " + " → ".join(k.upper() for k, down in self.key_events if down) + "\n" + str(path))
        if passed and self.mode.currentIndex() + 1 < self.mode.count():
            self.mode.setCurrentIndex(self.mode.currentIndex() + 1)
        self.session = ""
        self.ready()

    def cancel(self):
        self.controller.cancel_practice_session(session_id=self.session)

    def closeEvent(self, event):
        if self.busy:
            if self.stop.isEnabled():
                self.cancel()
            event.ignore()
            return
        event.accept()


if __name__ == "__main__":
    app = QApplication([])
    starport = "--starport" in sys.argv
    defense = "--defense" in sys.argv
    folder = ROOT / "runs" / ("t8_starport" if defense else "starport_exam" if starport else "goal_switch_exam") / uuid4().hex
    folder.mkdir(parents=True)
    controller = KoyoriDesktopShellController(project_root=ROOT)
    window = Exam(controller, folder, door="--door" in sys.argv, starport=starport, defense=defense)
    window.show()
    app.exec()
