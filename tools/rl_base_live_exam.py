"""Interactive Windows live exam for Koyori's RL Base (Contextual Bandit + Fog-of-War Scouting).

Run from the repository root while Koyori Home and Resident are up and idle:
    tools\\start_rl_base_live_exam.cmd

Part 1 (Contextual Bandit pi(a|s)):
  Two attack skills (F / G, randomly wired) share the exact same goal and have ZERO shield
  preconditions. One only defeats the boss when the blue shield lamp is ON; the other only
  defeats the boss when the shield is OFF. After two cold-start sessions, Koyori must hit
  on the FIRST try with zero misses in both states using persisted AP2 context_features.

Part 2 (Red Alert Fog-of-War Belief Scouting):
  Enemy build order (barracks_rush vs refinery_eco) is hidden under fog. Resident evaluates
  belief & Shannon information gain over real window pixels via `cognition_belief_evaluate`,
  dispatches Scout (H) through real AP1 + Unique Runner to lift fog, prunes the contradicted
  hypothesis on fresh pixels, and dispatches the exact counter skill (J or K).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Any
from uuid import uuid4

from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from automation_studio.action_effect_verification import evaluate_verifiable_environment_reward
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.practice_control_center import (
    build_practice_goal_spec,
    build_practice_session_request_from_profile,
    prefill_practice_permission_from_window_target,
)
from tools.goal_switch_exam import observation_asset

ROOT = Path(__file__).resolve().parents[1]

LAMP_SPECS: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("ui.boss_shield.active", "Boss 护盾", (32, 92, 255)),
    ("ui.target_down.active", "目标击破", (37, 219, 120)),
    ("ui.scout_done.active", "迷雾已掀开", (245, 200, 35)),
    ("ui.intel_barracks.active", "敌方兵营", (255, 115, 25)),
    ("ui.intel_refinery.active", "敌方矿厂", (173, 78, 235)),
    ("ui.counter_rush.active", "反快攻堡垒", (20, 200, 210)),
    ("ui.counter_eco.active", "掠夺反矿厂", (233, 65, 125)),
)

FOG_HYPOTHESES: tuple[dict[str, Any], ...] = (
    {
        "hypothesis_id": "barracks_rush",
        "proposition": "敌方兵营快攻开局",
        "prior_probability": 0.5,
        "expected_facts": {
            "ui.intel_barracks.active": True,
            "ui.intel_refinery.active": False,
        },
        "inferred_facts": {"enemy.opening": "barracks_rush"},
        "recommended_goal_predicate": {
            "scene_path": "ui.counter_rush.active",
            "operator": "eq",
            "expected": True,
        },
    },
    {
        "hypothesis_id": "refinery_eco",
        "proposition": "敌方矿厂运营开局",
        "prior_probability": 0.5,
        "expected_facts": {
            "ui.intel_refinery.active": True,
            "ui.intel_barracks.active": False,
        },
        "inferred_facts": {"enemy.opening": "refinery_eco"},
        "recommended_goal_predicate": {
            "scene_path": "ui.counter_eco.active",
            "operator": "eq",
            "expected": True,
        },
    },
)

FOG_SCOUT_QUESTIONS: tuple[dict[str, Any], ...] = (
    {
        "question_id": "scout_enemy_base",
        "question": "派出侦察兵掀开敌方基地迷雾",
        "scene_paths": ["ui.intel_barracks.active", "ui.intel_refinery.active"],
        "scout_goal_predicate": {
            "scene_path": "ui.scout_done.active",
            "operator": "eq",
            "expected": True,
        },
        "cost": 1.0,
    },
)


class RLArenaBoard:
    """Independent ground-truth world for real-window RL & Fog-of-War exams."""

    keys = "fghjk"
    paths = tuple(item[0] for item in LAMP_SPECS)
    labels = tuple(item[1] for item in LAMP_SPECS)
    colors = tuple(item[2] for item in LAMP_SPECS)
    modes = (
        "① 护盾态 · 冷启动学习（无规则摸索）",
        "② 无盾态 · 冷启动学习（探索另一分支）",
        "③ 护盾态 · 策略验收（必须首击破盾、零试错）",
        "④ 无盾态 · 策略验收（必须首击连斩、零试错）",
        "⑤ 红警迷雾 · 敌方兵营快攻（侦察→剪枝→反制）",
        "⑥ 红警迷雾 · 敌方矿厂运营（侦察→剪枝→反制）",
    )

    def __init__(self, *, shuffle: bool = True):
        attack_roles = ["shield_breaker", "fast_slash"]
        if shuffle:
            secrets.SystemRandom().shuffle(attack_roles)
        self.roles: dict[str, str] = {
            "f": attack_roles[0],
            "g": attack_roles[1],
            "h": "scout",
            "j": "counter_rush",
            "k": "counter_eco",
        }
        self.shield_breaker_key = next(k for k, v in self.roles.items() if v == "shield_breaker")
        self.fast_slash_key = next(k for k, v in self.roles.items() if v == "fast_slash")
        self.mode: int | None = None
        self.teaching_key: str | None = None
        self.secret_opening: str | None = None
        self.events: list[str] = []
        self.lit: set[int] = set()

    def role_label(self, key: str) -> str:
        return {
            "shield_breaker": "重击破盾（对有盾生效）",
            "fast_slash": "迅捷连斩（对无盾生效）",
            "scout": "派出侦察兵（掀开迷雾）",
            "counter_rush": "地堡反快攻（反兵营）",
            "counter_eco": "掠夺反矿厂（反矿厂）",
        }[self.roles[key]]

    def intent_for(self, key: str) -> str:
        return "defeat_boss" if key in ("f", "g") else "fog_tactics"

    def goal_lamp_for(self, key: str) -> int:
        role = self.roles[key]
        if role in ("shield_breaker", "fast_slash"):
            return 1
        if role == "scout":
            return 2
        if role == "counter_rush":
            return 5
        return 6

    def lesson(self, key: str) -> dict[str, Any]:
        # Crucially, attack skills declare ZERO shield preconditions so Koyori must
        # learn state-conditioned policy pi(a|s) purely from AP2 verified experience.
        lamp_idx = self.goal_lamp_for(key)
        return {
            "expected_postcondition": {
                "scene_path": self.paths[lamp_idx],
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.25,
            },
            "required_scene_preconditions": [],
        }

    def prepare_teach(self, key: str) -> None:
        self.mode = None
        self.teaching_key = key
        self.secret_opening = None
        self.events = []
        self.lit = {0} if self.roles[key] == "shield_breaker" else set()

    def reset_mode(self, mode: int) -> None:
        self.mode = int(mode)
        self.teaching_key = None
        self.events = []
        if mode in (0, 2):
            self.secret_opening = None
            self.lit = {0}
        elif mode in (1, 3):
            self.secret_opening = None
            self.lit = set()
        elif mode == 4:
            self.secret_opening = "barracks_rush"
            self.lit = set()
        elif mode == 5:
            self.secret_opening = "refinery_eco"
            self.lit = set()
        else:
            raise ValueError(f"unsupported exam mode: {mode}")

    def release(self, key: str) -> None:
        self.events.append(key)
        role = self.roles.get(key)
        if self.teaching_key is not None:
            if key == self.teaching_key:
                self.lit.add(self.goal_lamp_for(key))
            return
        if role == "shield_breaker":
            if 0 in self.lit:
                self.lit.add(1)
        elif role == "fast_slash":
            if 0 not in self.lit:
                self.lit.add(1)
        elif role == "scout":
            self.lit.add(2)
            if self.secret_opening == "barracks_rush":
                self.lit.add(3)
            elif self.secret_opening == "refinery_eco":
                self.lit.add(4)
        elif role == "counter_rush":
            if self.secret_opening == "barracks_rush" and 2 in self.lit:
                self.lit.add(5)
        elif role == "counter_eco":
            if self.secret_opening == "refinery_eco" and 2 in self.lit:
                self.lit.add(6)


def _valid_attempt_row(row: dict[str, Any], expected_session_id: str, expected_cap_id: str, expected_hit: bool) -> bool:
    run = row.get("canonical_run") or {}
    receipt = run.get("terminal_receipt") or {}
    cleanup = receipt.get("terminal_cleanup_receipt") or {}
    post = row.get("postcondition") or {}
    return bool(
        receipt.get("ok")
        and row.get("session_id") == expected_session_id
        and (row.get("proposal") or {}).get("capability_ids") == [expected_cap_id]
        and run.get("run_id")
        and run.get("run_id") == receipt.get("run_id") == post.get("source_run_id")
        and receipt.get("unique_runner")
        and receipt.get("identity_match")
        and cleanup.get("cleanup_complete")
        and cleanup.get("terminal_input_release_confirmed")
        and post.get("fresh_observation")
        and post.get("observed") is expected_hit
    )


def grade_combat_exam(
    board: RLArenaBoard,
    ids: dict[str, str],
    status: dict[str, Any],
    episodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade Modes 0-3 (Contextual Bandit combat learning & zero-miss verification)."""
    attempts = [row for row in episodes if (row.get("canonical_run") or {}).get("run_id")]
    shielded = board.mode in (0, 2)
    strict_first_hit = board.mode in (2, 3)
    expected_key = board.shield_breaker_key if shielded else board.fast_slash_key
    keys = list(board.events)
    context_values = [
        ((row.get("environment") or {}).get("context_features") or {}).get("ui.boss_shield.active")
        for row in attempts
    ]
    report = {
        "mode": board.mode,
        "shielded": shielded,
        "strict_first_hit": strict_first_hit,
        "expected_key": expected_key,
        "keys": keys,
        "attempt_count": len(attempts),
        "context_shield_recorded": context_values,
        "state": status.get("state"),
        "reason": status.get("reason"),
        "passed": False,
    }
    if not attempts or len(attempts) != len(keys) or status.get("action_count") != len(attempts):
        return report
    if 1 not in board.lit or status.get("state") != "COMPLETED" or status.get("reason") != "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS":
        return report
    if strict_first_hit and (len(attempts) != 1 or keys != [expected_key]):
        return report
    if keys[-1] != expected_key:
        return report
    for idx, (key, row) in enumerate(zip(keys, attempts)):
        hit = idx == len(keys) - 1
        if not _valid_attempt_row(row, str(status.get("session_id", "")), ids[key], hit):
            return report
    report["passed"] = True
    return report


def grade_fog_exam(
    board: RLArenaBoard,
    ids: dict[str, str],
    belief_before: dict[str, Any],
    scout_status: dict[str, Any],
    scout_episodes: list[dict[str, Any]],
    belief_after: dict[str, Any],
    counter_status: dict[str, Any],
    counter_episodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade Modes 4-5 (Belief scouting -> hypothesis pruning -> targeted counter)."""
    expected_counter_key = "j" if board.secret_opening == "barracks_rush" else "k"
    expected_lamp = 5 if board.secret_opening == "barracks_rush" else 6
    other_hypothesis = "refinery_eco" if board.secret_opening == "barracks_rush" else "barracks_rush"
    scout_attempts = [r for r in scout_episodes if (r.get("canonical_run") or {}).get("run_id")]
    counter_attempts = [r for r in counter_episodes if (r.get("canonical_run") or {}).get("run_id")]

    reward_report = None
    if counter_attempts:
        receipt = (counter_attempts[-1].get("canonical_run") or {}).get("terminal_receipt") or {}
        lamp_path = board.paths[expected_lamp]
        before_scene = {"fresh": True, "ui": {lamp_path.split(".")[1]: {"active": False}}}
        after_scene = {"fresh": True, "ui": {lamp_path.split(".")[1]: {"active": expected_lamp in board.lit}}}
        reward_report = evaluate_verifiable_environment_reward(
            before_scene=before_scene,
            after_scene=after_scene,
            receipt=receipt,
            reward_terms=[{"scene_path": lamp_path, "equals": True, "weight": 1.0}],
            done_predicates=[{"scene_path": lamp_path, "operator": "eq", "expected": True}],
        )

    passed = bool(
        belief_before.get("recommended_action_kind") == "SCOUT"
        and belief_before.get("recommended_question_id") == "scout_enemy_base"
        and belief_after.get("recommended_action_kind") == "COMMIT_COUNTER"
        and belief_after.get("leading_hypothesis_id") == board.secret_opening
        and other_hypothesis in (belief_after.get("eliminated_ids") or [])
        and board.events == ["h", expected_counter_key]
        and len(scout_attempts) == 1
        and len(counter_attempts) == 1
        and _valid_attempt_row(scout_attempts[0], str(scout_status.get("session_id", "")), ids["h"], True)
        and _valid_attempt_row(counter_attempts[0], str(counter_status.get("session_id", "")), ids[expected_counter_key], True)
        and expected_lamp in board.lit
        and reward_report is not None
        and reward_report.get("verifiable") is True
        and reward_report.get("done") is True
        and float(reward_report.get("reward", 0.0)) > 0.9
    )
    return {
        "mode": board.mode,
        "secret_opening": board.secret_opening,
        "keys": list(board.events),
        "belief_before": {
            "posteriors": belief_before.get("posteriors"),
            "entropy_bits": belief_before.get("entropy_bits"),
            "recommended_action_kind": belief_before.get("recommended_action_kind"),
            "information_gains": belief_before.get("information_gains"),
        },
        "belief_after": {
            "posteriors": belief_after.get("posteriors"),
            "eliminated_ids": belief_after.get("eliminated_ids"),
            "leading_hypothesis_id": belief_after.get("leading_hypothesis_id"),
            "recommended_action_kind": belief_after.get("recommended_action_kind"),
        },
        "verifiable_reward": reward_report,
        "passed": passed,
    }


class Call(QThread):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.error: str | None = None
        self.value: Any = None

    def run(self):
        try:
            self.value = self.operation()
        except (RuntimeError, OSError, ValueError) as exc:
            self.error = str(exc)


class RLBaseLiveExamWindow(QWidget):
    def __init__(self, controller: KoyoriDesktopShellController, folder: Path):
        super().__init__()
        self.controller = controller
        self.folder = folder
        self.tag = "exam.rl." + folder.name[:16]
        self.board = RLArenaBoard(shuffle=True)
        self.ids = {k: f"{self.tag}.{k}" for k in self.board.keys}
        self.key_events: list[tuple[str, bool]] = []
        self.index = 0
        self.busy = False
        self.bound = False
        self.session = ""
        self.profile: dict[str, Any] | None = None
        self.fog_stage = 0
        self.fog_belief_before: dict[str, Any] | None = None
        self.fog_scout_status: dict[str, Any] | None = None
        self.fog_scout_episodes: list[dict[str, Any]] = []
        self.fog_belief_after: dict[str, Any] | None = None
        self.hwnd = 0

        self.setWindowTitle("Koyori · 通用 RL 底座与战争迷雾实机演练台 · " + folder.name[:8])
        self.setStyleSheet(
            "QWidget {background:#151b23;color:#eee} "
            "QPushButton,QComboBox {background:#344255;padding:7px;border-radius:4px} "
            "QPushButton:disabled {color:#8998ad}"
        )
        self.resize(780, 560)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "上半场（①–④）：F/G 攻击技能随机接线、无护盾前置规则，检验 Koyori 跨会话学会「有盾破盾、无盾连斩」。\n"
            "下半场（⑤–⑥）：红警战争迷雾，经 Resident IPC 实时评估后验与信息增益 → 派侦察(H) → 剪枝 → 反制(J/K)。\n"
            "请保持本窗口前台且完整可见，演练期间不要手动按键。"
        ))

        self.lamps: list[QLabel] = [QLabel(text) for text in self.board.labels]
        for label in self.lamps:
            label.setAlignment(Qt.AlignCenter)
            label.setMinimumHeight(88)
            label.setMinimumWidth(110)

        row_combat = QHBoxLayout()
        for label in self.lamps[:2]:
            row_combat.addWidget(label)
        layout.addLayout(row_combat)

        row_fog = QHBoxLayout()
        for label in self.lamps[2:]:
            row_fog.addWidget(label)
        layout.addLayout(row_fog)
        self.render_lamps()

        self.log = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.log)
        self.log.appendPlainText(
            "请先启动 Koyori Home 和 Resident，并确认当前空闲。\n"
            "准备会临时切换窗口绑定及只读像素观察，逐项实测并经你人工批准写入 5 项演练技能。\n"
            "不会覆盖旧能力；演练结束后请在 Home 恢复原绑定与观察源，按需撤销 exam.rl.* 技能。"
        )

        self.mode = QComboBox()
        self.mode.addItems(self.board.modes)
        layout.addWidget(QLabel("当前演练科目（通过后自动切到下一题，每题仍需手动点击确认开考）"))
        layout.addWidget(self.mode)

        self.action = QPushButton("绑定独立演练窗口并配置像素观察")
        self.action.clicked.connect(self.advance)
        layout.addWidget(self.action)

        self.stop = QPushButton("停止当前 AP1 演练")
        self.stop.setEnabled(False)
        self.stop.clicked.connect(self.cancel)
        layout.addWidget(self.stop)

        self.setFocusPolicy(Qt.StrongFocus)

    def render_lamps(self) -> None:
        for i, label in enumerate(self.lamps):
            color = f"rgb{self.board.colors[i]}" if i in self.board.lit else "#303841"
            label.setStyleSheet(f"background:{color};color:white;font-size:18px;font-weight:bold;border-radius:6px")

    def event(self, event):
        if event.type() in (event.Type.KeyPress, event.Type.KeyRelease) and event.key() in map(ord, self.board.keys.upper()):
            if self.busy and not event.isAutoRepeat():
                key = chr(event.key()).lower()
                down = event.type() == event.Type.KeyPress
                self.key_events.append((key, down))
                if not down:
                    self.board.release(key)
                    self.render_lamps()
            return True
        return super().event(event)

    def confirm(self, message: str) -> bool:
        return (
            QMessageBox.question(self, "实机演练确认", message, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            == QMessageBox.Yes
        )

    def call(self, fn, done) -> None:
        self.busy = True
        self.action.setEnabled(False)
        self.mode.setEnabled(False)
        self.setFocus()
        self.worker = Call(fn)
        self.done = done
        self.worker.finished.connect(self.dispatch)
        self.worker.start()

    def dispatch(self) -> None:
        if self.worker.error is not None:
            self.fail(self.worker.error)
        else:
            self.done(self.worker.value)

    def ready(self) -> None:
        self.busy = False
        self.action.setEnabled(True)
        self.mode.setEnabled(True)

    def fail(self, message: str) -> None:
        self.log.appendPlainText("中止 · " + message + "\n请在 Home 核验运行状态与授权。")
        self.busy = False
        self.stop.setEnabled(False)
        self.action.setEnabled(True)
        self.mode.setEnabled(True)

    def check_target(self) -> dict[str, Any]:
        target = self.controller.window_target_status()
        lease = target.get("runtime_lease") or {}
        if (lease.get("runtime_hwnd"), lease.get("runtime_pid"), target.get("active_profile_id")) != (
            self.hwnd, os.getpid(), self.tag
        ):
            raise ValueError("绑定已变化，拒绝派发")
        return target

    def prepare(self) -> None:
        practice = self.controller.practice_session_status()
        if not practice["available"]:
            raise ValueError(practice["reason"])
        if (
            (practice["state"] != "IDLE" and not practice["terminal"])
            or self.controller.active_run_ids()
            or self.controller.environment_snapshot()["active_task"]
        ):
            raise ValueError("请先停止当前任务，再绑定演练窗口")
        self.controller.bind_window_target_selected(hwnd=self.hwnd, profile_id=self.tag, display_name=self.tag)
        target = self.check_target()
        env = self.controller.environment_snapshot()
        self.controller.configure_observation(
            source_blueprint_path=observation_asset(self.folder, self.board.paths, self.board.colors),
            require_idle=True,
            expected_window_lease=target["runtime_lease"],
            expected_configuration_revision=env["configuration_revision"],
        )

    def prepared(self, _) -> None:
        self.bound = True
        self.action.setText("实测第 1 / 5 项演练技能")
        self.log.appendPlainText("已绑定本窗口并启动只读像素观察。按按钮逐项验证 5 个技能，期间不要手动按键。")
        self.ready()

    def train(self) -> dict[str, Any]:
        key = self.board.keys[self.index]
        name = f"RL演练 {self.folder.name[:6]} · {key.upper()}"
        self.check_target()
        body = self.controller.author_deterministic_body_action(display_name=name, key=key, duration_s=0.08)
        entry = self.controller.import_body_vocabulary_blueprint(
            blueprint_path=body["blueprint_path"], target_profile_id=self.tag
        )["entry"]
        self.check_target()
        return self.controller.verify_gameplay_skill(
            body_action_ref=entry["body_action_ref"],
            backend_id="targeted_win32_message",
            capability_id=self.ids[key],
            display_name=name,
            goal_intent=self.board.intent_for(key),
            **self.board.lesson(key),
            operator_confirmed_real_input=True,
        )

    def review(self, result: dict[str, Any]) -> None:
        key = self.board.keys[self.index]
        if not result.get("ok") or self.key_events != [(key, True), (key, False)]:
            self.fail("验证未通过或按键记录不一致 · " + str(result.get("reason", self.key_events)))
            return
        cand = result["candidate"]
        if self.confirm(
            f"{cand['capability_id']}\n"
            f"按键 {key.upper()} → {self.board.role_label(key)}\n"
            f"Run {cand['run']['run_id']}\n"
            "确认批准并写入当前能力库？"
        ):
            self.call(
                lambda: self.controller.approve_verified_gameplay_skill(
                    candidate_id=cand["candidate_id"],
                    expected_candidate_hash=cand["candidate_hash"],
                ),
                self.admitted,
            )
        else:
            self.ready()

    def admitted(self, result: dict[str, Any]) -> None:
        self.log.appendPlainText("已入库 · " + result["candidate"]["capability_id"])
        self.index += 1
        if self.index == len(self.ids):
            self.action.setText("开始当前演练科目")
            self.log.appendPlainText("5 项技能全部就绪！现在按顺序从①跑到⑥即可完整验收状态学习与战争迷雾。")
        else:
            self.action.setText(f"实测第 {self.index + 1} / {len(self.ids)} 项演练技能")
        self.ready()

    def advance(self) -> None:
        if not self.bound:
            if self.confirm("将 Resident 绑定到本窗口，切换为只读窗口像素观察。确认当前无其他任务？"):
                self.hwnd = int(self.winId())
                self.call(self.prepare, self.prepared)
            return
        self.key_events.clear()
        if self.index < len(self.ids):
            key = self.board.keys[self.index]
            if self.confirm(
                f"创建并导入演练按键蓝图，允许向本窗口实发一次 {key.upper()} 键，"
                f"验证「{self.board.role_label(key)}」。仅本次有效。"
            ):
                self.board.prepare_teach(key)
                self.render_lamps()
                QTimer.singleShot(300, lambda: self.call(self.train, self.review))
            return

        mode_idx = self.mode.currentIndex()
        is_fog = mode_idx >= 4
        allowed_keys = "H/J/K" if is_fog else "F/G"
        if not self.confirm(
            f"允许本次演练向本窗口实发 {allowed_keys}，科目：{self.mode.currentText()}。\n"
            "全部走正式 PP1 授权、唯一 Runner 与终态释键确认，可随时停止或人工接管。"
        ):
            return

        self.board.reset_mode(mode_idx)
        self.render_lamps()
        self.fog_stage = 0
        self.fog_belief_before = None
        self.fog_scout_status = None
        self.fog_scout_episodes = []
        self.fog_belief_after = None

        # Allow DWM/WGC to present freshly rendered lamp colors before Resident captures.
        if is_fog:
            self.busy = True
            self.action.setEnabled(False)
            self.mode.setEnabled(False)
            QTimer.singleShot(400, self.run_fog_stage_1_belief)
        else:
            self.busy = True
            self.action.setEnabled(False)
            self.mode.setEnabled(False)
            QTimer.singleShot(400, lambda: self.call(self.start_combat_ap1, self.started))

    def _start_ap1_for_goal(
        self,
        *,
        cap_ids: list[str],
        goal_intent: str,
        goal_predicate: dict[str, Any],
        max_actions: int,
        max_failures: int,
    ) -> dict[str, Any]:
        target = self.check_target()
        profile = prefill_practice_permission_from_window_target(
            target,
            profile_id="trial.rl." + uuid4().hex,
            capability_ids=sorted(cap_ids),
            valid_until_ms=int(time.time() * 1000) + 45000,
            budget=dict(max_actions=max_actions, max_failures=max_failures, max_session_duration_ms=30000),
        )
        goal = build_practice_goal_spec(
            goal_spec_id="rl_goal",
            scene_path=str(goal_predicate["scene_path"]),
            operator=str(goal_predicate.get("operator", "eq")),
            expected=goal_predicate.get("expected", True),
            goal_intent=goal_intent,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=sorted(cap_ids),
        )
        self.profile = self.controller.upsert_practice_permission(profile=profile, expected_profile_revision=0)["profile"]
        accepted = False
        try:
            request = build_practice_session_request_from_profile(
                self.profile, goals=[goal], completion_policy="first_observed_success"
            )
            result = self.controller.start_practice_session(request=request)
            accepted = bool(result.get("accepted"))
            return result
        finally:
            if not accepted:
                self.disable_profile()

    def start_combat_ap1(self) -> dict[str, Any]:
        return self._start_ap1_for_goal(
            cap_ids=[self.ids["f"], self.ids["g"]],
            goal_intent="defeat_boss",
            goal_predicate={"scene_path": "ui.target_down.active", "operator": "eq", "expected": True},
            max_actions=3,
            max_failures=2,
        )

    def run_fog_stage_1_belief(self) -> None:
        self.fog_stage = 1
        self.call(
            lambda: self.controller.evaluate_cognition_belief(
                hypotheses=FOG_HYPOTHESES,
                scout_questions=FOG_SCOUT_QUESTIONS,
                goal_intent="fog_tactics",
                permitted_ids=[self.ids["h"], self.ids["j"], self.ids["k"]],
            ),
            self.on_fog_belief_before,
        )

    def on_fog_belief_before(self, belief: dict[str, Any]) -> None:
        self.fog_belief_before = belief
        self.log.appendPlainText(
            f"[迷雾阶段 1 · 实时信念] 后验={belief.get('posteriors')} · 熵={belief.get('entropy_bits')} bit · "
            f"推荐={belief.get('recommended_action_kind')} ({belief.get('recommended_question_id')}) · "
            f"信息增益={belief.get('information_gains')}"
        )
        goal_pred = belief.get("recommended_goal_predicate")
        if belief.get("recommended_action_kind") != "SCOUT" or not isinstance(goal_pred, dict):
            self.fail(f"预期推荐 SCOUT，实际得到: {belief.get('recommended_action_kind')}")
            return
        self.call(
            lambda: self._start_ap1_for_goal(
                cap_ids=[self.ids["h"], self.ids["j"], self.ids["k"]],
                goal_intent="fog_tactics",
                goal_predicate=goal_pred,
                max_actions=2,
                max_failures=1,
            ),
            self.started,
        )

    def run_fog_stage_2_belief(self) -> None:
        self.fog_stage = 2
        self.call(
            lambda: self.controller.evaluate_cognition_belief(
                hypotheses=FOG_HYPOTHESES,
                scout_questions=FOG_SCOUT_QUESTIONS,
                goal_intent="fog_tactics",
                permitted_ids=[self.ids["h"], self.ids["j"], self.ids["k"]],
            ),
            self.on_fog_belief_after,
        )

    def on_fog_belief_after(self, belief: dict[str, Any]) -> None:
        self.fog_belief_after = belief
        self.log.appendPlainText(
            f"[迷雾阶段 2 · 剪枝更新] 已观测={belief.get('observed_facts')} · "
            f"排除={belief.get('eliminated_ids')} · 后验={belief.get('posteriors')} · "
            f"推荐={belief.get('recommended_action_kind')} → {belief.get('recommended_goal_predicate')}"
        )
        goal_pred = belief.get("recommended_goal_predicate")
        if belief.get("recommended_action_kind") != "COMMIT_COUNTER" or not isinstance(goal_pred, dict):
            self.fail(f"侦察后预期 COMMIT_COUNTER，实际得到: {belief.get('recommended_action_kind')}")
            return
        self.call(
            lambda: self._start_ap1_for_goal(
                cap_ids=[self.ids["h"], self.ids["j"], self.ids["k"]],
                goal_intent="fog_tactics",
                goal_predicate=goal_pred,
                max_actions=2,
                max_failures=1,
            ),
            self.started,
        )

    def started(self, result: dict[str, Any]) -> None:
        if not result.get("accepted"):
            self.fail(str(result.get("reason", "AP1_REJECTED")))
            return
        self.session = result["session"]["session_id"]
        self.log.appendPlainText(self.session + " · 已交给 Resident 唯一 Runner")
        self.stop.setEnabled(True)
        self.poll()

    def poll(self) -> None:
        self.call(self.controller.practice_session_status, self.on_status)

    def on_status(self, value: dict[str, Any]) -> None:
        if value.get("session_id") != self.session:
            self.fail("AP1 会话已变化")
            return
        if not value.get("terminal"):
            QTimer.singleShot(300, self.poll)
            return
        self.stop.setEnabled(False)
        self.terminal = value
        self.call(self.collect, self.on_collected)

    def disable_profile(self) -> None:
        if self.profile is None:
            return
        self.controller.set_practice_permission_enabled(
            profile_id=self.profile["profile_id"],
            expected_profile_revision=self.profile["profile_revision"],
            enabled=False,
        )
        self.profile = None

    def collect(self) -> list[dict[str, Any]]:
        self.disable_profile()
        return self.controller.query_practice_episodes(session_id=self.session, limit=8)["records"]

    def on_collected(self, records: list[dict[str, Any]]) -> None:
        if self.fog_stage == 1:
            self.fog_scout_status = self.terminal
            self.fog_scout_episodes = records
            self.session = ""
            stage1_state = str((self.terminal or {}).get("state", "") or "")
            stage1_reason = str((self.terminal or {}).get("reason", "") or "")
            attempts = [r for r in records if r["canonical_run"].get("run_id")]
            stage1_observed = len(attempts) == 1 and _valid_attempt_row(
                attempts[0], self.terminal["session_id"], self.ids["h"], True
            )
            if (
                stage1_state != "COMPLETED"
                or stage1_reason != "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
                or not stage1_observed
                or self.board.goal_lamp_for("h") not in self.board.lit
            ):
                detail = stage1_reason or stage1_state or "STAGE1_UNOBSERVED"
                self.fog_stage = 0
                self.fail(f"迷雾阶段 1 未取得明确侦察效果（{stage1_state}: {detail}），已立即中止，不再申请阶段 2")
                return
            # Wait briefly so Resident's WGC capture observes the newly revealed intel lamp.
            QTimer.singleShot(450, self.run_fog_stage_2_belief)
            return

        if self.fog_stage == 2:
            report = grade_fog_exam(
                self.board,
                self.ids,
                self.fog_belief_before or {},
                self.fog_scout_status or {},
                self.fog_scout_episodes,
                self.fog_belief_after or {},
                self.terminal,
                records,
            )
            reward_info = report.get("verifiable_reward") or {}
            extra = (
                f" · 可验证奖励={reward_info.get('reward')} (done={reward_info.get('done')})"
                if reward_info
                else ""
            )
        else:
            report = grade_combat_exam(self.board, self.ids, self.terminal, records)
            extra = f" · AP2记录护盾特征={report['context_shield_recorded']}"

        passed = bool(report["passed"])
        evidence = {
            "report": report,
            "goal": self.mode.currentText(),
            "roles": self.board.roles,
            "key_events": self.key_events,
            "terminal": self.terminal,
            "episodes": records,
        }
        path = self.folder / (uuid4().hex + ".json")
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        verdict = "通过" if passed else "未通过"
        keys_str = " → ".join(k.upper() for k in self.board.events)
        self.log.appendPlainText(
            f"【{verdict}】{self.mode.currentText()}\n"
            f"按键序列: {keys_str}{extra}\n"
            f"回执证据: {path}"
        )
        if passed and self.mode.currentIndex() + 1 < self.mode.count():
            self.mode.setCurrentIndex(self.mode.currentIndex() + 1)
        self.session = ""
        self.fog_stage = 0
        self.ready()

    def cancel(self) -> None:
        if self.session:
            self.controller.cancel_practice_session(session_id=self.session)

    def closeEvent(self, event) -> None:
        if self.busy:
            if self.stop.isEnabled():
                self.cancel()
            event.ignore()
            return
        event.accept()


if __name__ == "__main__":
    app = QApplication([])
    folder = ROOT / "runs" / "rl_base_live_exam" / uuid4().hex
    folder.mkdir(parents=True)
    window = RLBaseLiveExamWindow(KoyoriDesktopShellController(project_root=ROOT), folder)
    window.show()
    app.exec()
