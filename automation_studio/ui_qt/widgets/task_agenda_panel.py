"""Review local evidence or authorize the Resident to progress a selected plan."""
import json
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget, QApplication)

from automation_studio.project_task_agenda import ProjectTaskAgenda
from automation_studio.project_task_plan import ProjectTaskPlanService
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.ui_qt.single_flight_read import SingleFlightRead


class TaskAgendaPanel(QWidget):
    def __init__(self, parent=None, *, controller=None, application_service=None):
        super().__init__(parent)
        if controller is None:
            from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
            controller = KoyoriDesktopShellController(project_root=Path(__file__).resolve().parents[3])
        self.controller, self.application_service = controller, application_service
        self.coordinator = None
        self.worker = None
        self.reader = SingleFlightRead(self)
        self.reader.ready.connect(lambda _: self._observed("正式观察证据已接收"))
        self.reader.failed.connect(lambda exc: self._observed(str(exc)))
        QApplication.instance().aboutToQuit.connect(self._shutdown)
        self.destroyed.connect(self._shutdown)
        layout = QVBoxLayout(self)
        note = QLabel("载入计划只恢复历史证据。推进前会核对当前窗口、许可和现场。关闭面板不会停止常驻端的任务。", self)
        note.setWordWrap(True); layout.addWidget(note)
        row = QHBoxLayout(); layout.addLayout(row)
        self.local_buttons = [
            self.button(row, "载入 Home 当前计划", self.load_plan, "LoadTaskAgenda"),
            self.button(row, "刷新协调状态", self.refresh, "RefreshTaskAgenda"),
            self.button(row, "取消本协调会话", self.cancel, "CancelTaskAgenda")]
        self.button(row, "读取常驻端许可", self.read_permissions, "ReadTaskAgendaPermissions")
        row = QHBoxLayout(); layout.addLayout(row)
        self.permission = QComboBox(self)
        self.permission.setObjectName("TaskAgendaPermission")
        self.permission.setPlaceholderText("选择已启用的练习许可")
        row.addWidget(self.permission, 1)
        self.start_button = self.button(row, "授权并推进计划…", self.start_agenda, "StartTaskAgenda")
        self.explore_button = self.button(row, "审阅可逆探索…", self.review_exploration, "ReviewExploration")
        self.explore_button.hide()
        self.confirm_button = self.button(row, "人工确认未决副作用…", self.resolve_pending, "ConfirmTaskAgenda")
        row = QHBoxLayout(); layout.addLayout(row)
        self.controls = [self.button(row, text, lambda cmd=cmd: self.control(cmd), name) for cmd, text, name in (
            ("stop", "停止推进", "StopTaskAgenda"), ("takeover", "人工接管", "TakeoverTaskAgenda"),
            ("emergency_stop", "紧急停止", "EmergencyStopTaskAgenda"))]
        self.agenda_id = ""
        self.resident_status = {}
        self.monitor = SingleFlightRead(self)
        self.monitor.ready.connect(self._resident_updated)
        self.monitor.failed.connect(lambda exc: self.status.setText(f"暂时读不到运行状态，请在常驻端核实。{exc}"))
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(lambda: self.monitor.request(self.controller.practice_task_agenda_status))
        self.items = QComboBox(self); self.items.setObjectName("TaskAgendaItems"); layout.addWidget(self.items)
        row = QHBoxLayout(); layout.addLayout(row)
        self.observe_button = self.button(row, "只读观察并核验", self.observe, "ObserveTaskAgenda")
        self.local_buttons.extend([self.observe_button,
            self.button(row, "人工复核…", self.review, "ReviewTaskAgenda"),
            self.button(row, "关联下一次工作台正式运行", self.arm, "ArmTaskAgendaRun")])
        self.status = QLabel("尚未载入计划；不会自动推理或运行。", self); layout.addWidget(self.status)
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.text = QPlainTextEdit(self); self.text.setReadOnly(True); self.text.setObjectName("TaskAgendaStatus")
        layout.addWidget(self.text)
        self._set_active(False)

    def _set_active(self, active):
        for button in self.controls:
            button.setEnabled(active)
        for button in self.local_buttons:
            button.setEnabled(not active)
        self.explore_button.setVisible(not active and bool(self.resident_status.get("exploration_request")))
        self.start_button.setEnabled(not active and self.coordinator is not None)
        self.confirm_button.setEnabled(not active and bool(self.coordinator and self.coordinator.manual_confirmation_items))
        self.permission.setEnabled(not active)
        if active:
            self.timer.start()
        else:
            self.timer.stop()

    def read_permissions(self):
        previous = self.permission.currentData()
        self.permission.clear()
        for profile in self.controller.practice_permission_profiles():
            if profile["enabled"]:
                self.permission.addItem(f"{profile['display_name']} · {profile['target_profile_id']} · r{profile['profile_revision']}", profile)
        self.permission.setCurrentIndex(self.permission.findData(previous) if previous else -1)
        self.status.setText("请选择本次许可。" if self.permission.count() else "请先在自主练习中创建并启用当前窗口的许可。")
        live = self.controller.practice_task_agenda_status()
        if live["active"]:
            self.agenda_id = live["agenda_id"]
            self._resident_updated(live)

    def review_exploration(self):
        self.start_agenda(experiment=self.resident_status["exploration_request"])

    def start_agenda(self, *, experiment=None):
        if self.worker is not None or self.coordinator.armed_item or self.coordinator.pending_run:
            raise ValueError("请先结束当前观察或运行关联。")
        profile = self.permission.currentData()
        if not profile:
            raise ValueError("请读取常驻端许可并明确选择本次使用的档位。")
        d = self.coordinator.definition
        bindings = [f"{i['title']} · {b['capability_id']}@{b['revision']}" for i in d["items"]
                    if (b := i.get("skill_binding"))]
        budget = profile["budget"]
        scope = "、".join(profile["capability_ids"])
        message = (f"计划《{d['goal']['title']}》第 {d['revision']} 版\n"
            f"许可 {profile['display_name']} · {profile['profile_id']} 第 {profile['profile_revision']} 版\n"
            f"绑定窗口 {profile['target_profile_id']} · 最多 {budget['max_actions']} 次动作，"
            f"{budget['max_session_duration_ms'] / 1000:g} 秒\n"
            "已绑定步骤\n" + ("\n".join(bindings) or "无") + f"\n可用技能（含前置）\n{scope}\n\n"
            "本次为实跑，允许在许可范围内发送真实键鼠输入。只读观察不派发输入。"
            "关闭面板后仍会继续，可随时人工接管或紧急停止。确认本次推进？")
        if experiment:
            keys = "\n".join(f"{c['key']} · {cid}@{c['revision']}" for cid, c in experiment["candidates"].items())
            message = (f"目标 {experiment['predicate']['scene_path']} · 绑定窗口 {profile['target_profile_id']}\n"
                       f"试探上限 {experiment['max_actions']} 次，{experiment['max_ms']/1000:g} 秒。\n{keys}\n"
                       "请先将所有开关和目标恢复至未激活状态。将以真实输入逐项尝试单键、双键及逆序复位。请确认每个键都能再次按下还原，"
                       "不会购买、删除或造成不可逆后果。可随时接管，结果仅供待审。确认全部可逆并授权本次试探？")
            if experiment.get("controls"):
                directions = "、".join(f"{title} {experiment['controls'][name]}" for name,title in
                                     (("up","上"),("down","下"),("left","左"),("right","右")))
                message = (f"空间探索 · 目标 {experiment['predicate']['scene_path']} · 窗口 {profile['target_profile_id']}\n"
                           f"移动 {directions}。其余键仅用于可逆交互。\n{keys}\n"
                           f"最多 {experiment['max_actions']} 次真实按键，{experiment['max_ms']/1000:g} 秒。"
                           "请确认方向正确、所有操作均可逆且无交易或删除风险。可随时接管。确认授权？")
        if QMessageBox.question(self, "确认本次实跑范围", message, QMessageBox.Yes | QMessageBox.Cancel,
                                QMessageBox.Cancel) != QMessageBox.Yes:
            return
        result = self.controller.start_practice_task_agenda(plan=d, profile=profile, operator_confirmed_real_input=True,
            **({"confirmed_reversible_experiment": experiment} if experiment else {}))
        self.agenda_id = result["agenda_id"]
        self.resident_status = result
        self.status.setText("常驻端已接收，等待第一项进度。")
        self._set_active(True)

    def control(self, command):
        self._resident_updated(self.controller.control_practice_task_agenda(agenda_id=self.agenda_id, command=command))

    def _resident_updated(self, result):
        if result["agenda_id"] != self.agenda_id:
            return
        self.resident_status = result
        view = result["projection"]
        current = view.get("current_item") or {}
        progress = f"{view['plan_title']} · 已验证 {view['verified_count']}/{view['total_subtasks']} 项"
        if result["active"]:
            self.status.setText(progress + " · " + (current.get("title") or "正在核对完成证据"))
            self._set_active(True)
            return
        self.agenda_id = ""
        self._set_active(False)
        reason = result["stop_reason"] or "本次推进结束"
        if result.get("assistance"):
            reason = f"探索停止，需要协助 · {result['assistance']['goal']} · {reason}"
        elif reason == "SURVEY_TARGET_OBSERVED":
            reason = "已重新观察并确认目标"
        elif result.get("proposal_id"):
            reason = "已送往待审蓝图，请审阅、实跑验证并绑定"
        elif result.get("exploration_request"):
            reason = ("旧版技能效果已被否定，请复位后审阅重新探索范围（尚未授权）"
                      if result["exploration_request"].get("rejected_run") else "缺少目标技能，可审阅探索范围（尚未授权）")
        release = {True: "已确认释键", False: "释键未确认，请检查安全隔离", None: "无本次释键证据"}
        self.status.setText(f"{progress} · {reason} · {release[result['terminal_input_release_confirmed']]}")
        self.perform(self._reload_selected)

    def resolve_pending(self):
        view = self.coordinator.task_status_projection()
        pending = view["unresolved_side_effects"][0]
        options = {"已核实生效，不再重做": "MARK_APPLIED", "已核实未生效，允许下一次授权后重做一次": "ALLOW_SINGLE_RETRY"}
        label = (f"{pending['title']} · {pending['reversibility']}\n运行 {pending['run_id']}\n"
                 f"回执 {pending['receipt_hash']}\n{pending['reason']}\n请核实现场。此次确认不启动任务，也不计为已验证经验。")
        choice, ok = QInputDialog.getItem(self, "人工确认未决副作用", label, list(options), 0, False)
        if not ok:
            return
        note, ok = QInputDialog.getText(self, choice, "请填写核查依据（必填）")
        if not ok or not note.strip():
            return
        self.controller.confirm_practice_task_agenda(plan=self.coordinator.definition, pending=pending,
            decision=options[choice], note=note, operator_confirmed_resolution=True)
        self._reload_selected()
        self.status.setText(choice + "。未启动推进。")

    def button(self, layout, text, method, name):
        b = QPushButton(text, self); b.setObjectName(name); b.clicked.connect(lambda: self.perform(method)); layout.addWidget(b)
        return b

    def perform(self, method):
        try: method()
        except (OSError, ValueError, RuntimeError) as exc:
            self.status.setText(str(exc))
            if self.coordinator is not None: self.refresh()

    def _service(self):
        home = KoyoriProjectHomeStore(self.controller.state_dir).load()
        entry = next((e for e in home.entries if e.project_id == home.active_project_id), None)
        if entry is None: raise ValueError("请先在 Home 打开 Project。")
        return ProjectTaskPlanService(entry.manifest_path)

    def load_plan(self):
        if self.worker is not None: raise ValueError("观察尚未结束，请等待结果。")
        if self.coordinator is not None:
            answer = QMessageBox.question(self, "新协调会话", "结束当前协调会话并重新载入计划？已提交的历史完成会保留；未完成的运行关联不会恢复。")
            if answer != QMessageBox.StandardButton.Yes: return
        self._reload_selected()
        history = self.coordinator.snapshot()["history"]
        self.status.setText(f"恢复 {history['restored_count']} 项历史完成。{history['reason']}；未启动运行。")

    def _reload_selected(self):
        if self.coordinator is not None:
            self.coordinator.cancel()
        self.coordinator = ProjectTaskAgenda(self._service(), observation_supplier=self.controller.observe_fresh_once,
            selected_plan_supplier=lambda: self._service().selected(), application_service=self.application_service)
        self.items.clear()
        for i in self.coordinator.definition["items"]:
            if i["kind"] == "SUBTASK": self.items.addItem(i["title"] + " · " + i["completion"]["kind"], i["item_id"])
        self._set_active(False)
        self.refresh()

    def refresh(self):
        if self.coordinator is None: return
        snapshot = self.coordinator.snapshot()
        projection = self.coordinator.task_status_projection()
        lines = [f"Plan {snapshot['plan_id']} · Revision {snapshot['plan_revision']} · {projection['plan_title']}",
                 f"Session {snapshot['session_id']} · {snapshot['session_status']}"]
        current = projection.get("current_item")
        lines.append(
            f"当前子任务：{current['title']}（{current['state']} · {current['completion_kind']}）"
            if current else "当前子任务：无待执行项"
        )
        lines.append(
            f"进度：已验证 {projection['verified_count']} / {projection['total_subtasks']} 项"
            + (f" · 最近效果 {projection['last_effect_state']}" if projection.get("last_effect_state") else "")
            + (f" · 核对 {projection['reconciliation_state']}" if projection.get("reconciliation_state") else "")
            + (" · 需人工确认（未知副作用禁自动重试）" if projection.get("manual_confirmation_required") else "")
            + (f" · 已回退重修 {len(projection['regressed_items'])} 项" if projection.get("regressed_items") else "")
            + (f" · 停止/等待原因：{projection['stop_reason']}" if projection.get("stop_reason") else "")
        )
        if projection.get("missing_capabilities"):
            titles = {row["item_id"]: row["title"] for row in projection["remaining_subtasks"]}
            miss_caps = "、".join(f"{m['capability_id']}@{m['revision']}({m['reason']})" if m["capability_id"]
                                 else titles[m["item_id"]] + "（未绑定）" for m in projection["missing_capabilities"])
            lines.append(f"缺失能力：{miss_caps}")
        if projection["unresolved_side_effects"]:
            lines.append("重启后仍待确认，已阻止重复执行。请核对现场或等待新的观察证据。")
        for step in projection["user_confirmed_subtasks"]:
            lines.append(f"人工确认生效 · {step['title']}（无因果验证）")
        for step in projection["remaining_subtasks"]:
            if step["completion_kind"] in {"ACTION_VERIFIED", "ACTION_THEN_SCENE"} and not step.get("skill_binding"):
                lines.append(f"缺少技能 · {step['title']}，请在任务计划中补绑。")
        for i in self.coordinator.agenda.items.values():
            detail = self.coordinator.details.get(i.item_ref, {})
            historical = f" · 历史完成时间 {detail['completed_at_ms']}（非当前条件/执行许可）" if "completed_at_ms" in detail else ""
            lines.append(f"{i.title}：{i.state}{historical} · {detail.get('reason', '')}")
        lines.append(f"历史保存：{snapshot['history']['status']} · {snapshot['history']['reason']}")
        self.text.setPlainText("\n".join(lines) + "\n\n原始协调投影：\n" + json.dumps(snapshot, ensure_ascii=False, indent=2))

    def observe(self):
        if self.coordinator is None: raise ValueError("请先载入计划。")
        if self.worker is not None: raise ValueError("当前观察尚未结束。")
        coordinator, item_id = self.coordinator, self.items.currentData()
        self.worker = True
        self.observe_button.setEnabled(False)
        self.reader.request(lambda: coordinator.observe(item_id))

    def _observed(self, message):
        self.status.setText(message)
        self.worker = None
        self.observe_button.setEnabled(True); self.refresh()

    def review(self):
        if self.coordinator is None: raise ValueError("请先载入计划。")
        self.coordinator._item(self.items.currentData())  # Revalidate the selected Plan before skipping an old confirmation.
        if self.coordinator.agenda.items[self.items.currentData()].state == "COMPLETED":
            self.status.setText("该项已有历史完成证据，无需重复确认。")
            return
        note, ok = QInputDialog.getText(self, "人工复核（不替代动作或场景验证）", "请输入确认依据：")
        if not ok: return
        d = self.coordinator.definition
        answer = QMessageBox.question(self, "确认当前子任务", f"Plan {d['plan_id']} / Revision {d['revision']}\n"
            f"{self.items.currentText()}\n确认依据：{note}\n仅 MANUAL_REVIEW 可由本次确认完成，继续？")
        self.coordinator.manual_review(self.items.currentData(), approved=answer == QMessageBox.StandardButton.Yes, note=note)
        self.refresh()

    def arm(self):
        if self.coordinator is None: raise ValueError("请先载入计划。")
        self.coordinator.arm_run(self.items.currentData()); self.refresh()
        self.status.setText("仅关联下一次正式运行；请使用原运行按钮。真实输入仍需原独立授权。")

    def bind_run(self, ticket):
        if self.coordinator is None: return
        if self.coordinator.armed_item and self.coordinator.application_service is None:
            from automation_studio.canonical_application_run_service import get_canonical_application_run_service
            self.coordinator.application_service = get_canonical_application_run_service()
        try: self.coordinator.bind_run(ticket)
        except (ValueError, RuntimeError, OSError) as exc: self.status.setText(str(exc))
        self.refresh()

    def accept_outcome(self, outcome):
        if self.coordinator is None: return
        try: self.coordinator.accept_outcome(outcome)
        except (ValueError, RuntimeError, OSError) as exc: self.status.setText(str(exc))
        self.refresh()

    def cancel(self):
        if self.coordinator is not None:
            self.coordinator.cancel(); self.refresh()
            self.status.setText("协调会话已取消；正在运行的 Canonical Run 请使用原停止入口控制。")

    def _shutdown(self):
        self.timer.stop()
        self.reader.close()
        self.monitor.close()
        if self.coordinator is not None: self.coordinator.cancel()
