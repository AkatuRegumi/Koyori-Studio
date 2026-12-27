"""Normal UI for B2 explicit EC3 coordination; never starts a run or a model."""
import json
from pathlib import Path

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
        note = QLabel("同一 Project / 计划版本可恢复已保存的历史完成证据；每次载入建立新的 EC3/BE4 会话。\n"
            "历史 COMPLETED 不保证当前条件满足，也不代表现在可执行；旧运行、关联票据及输入授权不会恢复。\n"
            "只读观察使用当前 Resident 来源，不自动应用 Project 资源。任务审阅与关联运行均不授予真实输入权限。\n"
            "精确技能绑定子任务须经由 AP1 与正式准入校验后执行；父里程碑/目标不自动完成。", self)
        note.setWordWrap(True); layout.addWidget(note)
        row = QHBoxLayout(); layout.addLayout(row)
        self.button(row, "载入 Home 当前计划", self.load_plan, "LoadTaskAgenda")
        self.button(row, "刷新协调状态", self.refresh, "RefreshTaskAgenda")
        self.button(row, "取消本协调会话", self.cancel, "CancelTaskAgenda")
        self.items = QComboBox(self); self.items.setObjectName("TaskAgendaItems"); layout.addWidget(self.items)
        row = QHBoxLayout(); layout.addLayout(row)
        self.observe_button = self.button(row, "只读观察并核验", self.observe, "ObserveTaskAgenda")
        self.button(row, "人工复核…", self.review, "ReviewTaskAgenda")
        self.button(row, "关联下一次 Workbench 正式运行", self.arm, "ArmTaskAgendaRun")
        self.status = QLabel("尚未载入计划；不会自动推理或运行。", self); layout.addWidget(self.status)
        self.text = QPlainTextEdit(self); self.text.setReadOnly(True); self.text.setObjectName("TaskAgendaStatus")
        layout.addWidget(self.text)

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
            self.coordinator.cancel()
        self.coordinator = ProjectTaskAgenda(self._service(), observation_supplier=self.controller.observe_fresh_once,
            selected_plan_supplier=lambda: self._service().selected(), application_service=self.application_service)
        self.items.clear()
        for i in self.coordinator.definition["items"]:
            if i["kind"] == "SUBTASK": self.items.addItem(i["title"] + " · " + i["completion"]["kind"], i["item_id"])
        history = self.coordinator.snapshot()["history"]
        self.status.setText(f"新 EC3/BE4 会话；恢复 {history['restored_count']} 项历史完成。{history['reason']}；未启动运行。")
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
            miss_caps = "、".join(f"{m['capability_id']}@{m['revision']}({m['reason']})" for m in projection["missing_capabilities"])
            lines.append(f"缺失能力：{miss_caps}")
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
        self.reader.close()
        if self.coordinator is not None: self.coordinator.cancel()
