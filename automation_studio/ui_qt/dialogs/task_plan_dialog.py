"""Ordinary Project plan authoring; explicit Brain proposals require human review."""
from copy import deepcopy
from difflib import unified_diff
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from automation_studio.project_task_plan import ProjectTaskPlanService, new_task_plan, _hash
from automation_studio.koyori_project_context import ROLE_TASK_PLAN
from automation_studio.brain_context_projection import brain_source_fact_from_task_plan

COMPLETIONS = {
    "MANUAL_REVIEW": "人工复核（仅声明，不代表已批准）",
    "ACTION_VERIFIED": "正式动作效果 VERIFIED",
    "SCENE_PREDICATE": "场景谓词满足（需正式新鲜证据）",
    "ACTION_THEN_SCENE": "动作 VERIFIED 后再确认场景",
    "OBSERVATION_ONLY": "正式只读观察完成（不代表目标满足）",
}


class TaskPlanDialog(QDialog):
    def __init__(self, parent, manifest_path, *, proposal_owner=None, current_project_id=None, registry=None):
        super().__init__(parent)
        self.service = ProjectTaskPlanService(manifest_path)
        self.setWindowTitle("跨运行任务计划 · 定义编辑")
        self.resize(1000, 760)
        self.draft = None
        self.current_id = ""
        self.loading = False
        self.dirty = False
        self.brain_owner = proposal_owner
        self.registry = registry
        self.review_owner = None
        self.current_project_id = current_project_id or (lambda: self.service.manifest.manifest.project_id)
        self.brain_candidate = None
        self.brain_busy = False
        root = QVBoxLayout(self)
        guide = QLabel("在这里定义项目的里程碑、子任务与完成条件。"
                       "蓝图里的动作、触发条件与分支在 Blueprint Studio 编排。\n"
                       "完成进度在 Workbench 的「运行 → 跨运行计划进度」查看。", self)
        guide.setWordWrap(True)
        root.addWidget(guide)
        self.plans = QComboBox(self); self.plans.setObjectName("TaskPlanSelection")
        root.addWidget(self.plans)
        self._brain_ui(root)
        self.registry = self.brain_owner.registry
        row = QHBoxLayout(); root.addLayout(row)
        self.button(row, "新建计划", self.new_plan, "NewTaskPlan")
        self.button(row, "打开选中计划", self.open_plan, "OpenTaskPlan")
        self.button(row, "设为 Project 当前计划", self.select_plan, "SelectCurrentTaskPlan")
        form = QFormLayout(); root.addLayout(form)
        self.goal_title = QLineEdit(self); self.goal_title.setObjectName("TaskPlanGoalTitle")
        self.goal_description = QLineEdit(self); self.goal_description.setObjectName("TaskPlanGoalDescription")
        form.addRow("目标名称", self.goal_title); form.addRow("目标描述", self.goal_description)
        split = QSplitter(self); root.addWidget(split, 1)
        self.tree = QTreeWidget(self); self.tree.setHeaderLabels(["里程碑 / 子任务", "完成条件声明"])
        self.tree.setObjectName("TaskPlanItems"); split.addWidget(self.tree)
        pane = QWidget(self); fields = QFormLayout(pane); split.addWidget(pane)
        self.title = QLineEdit(self); self.title.setObjectName("TaskPlanItemTitle")
        self.description = QPlainTextEdit(self); self.description.setMaximumHeight(90)
        self.description.setObjectName("TaskPlanItemDescription")
        self.parent_choice = QComboBox(self); self.parent_choice.setObjectName("TaskPlanItemParent")
        self.completion = QComboBox(self); self.completion.setObjectName("TaskPlanCompletion")
        for kind, label in COMPLETIONS.items(): self.completion.addItem(label, kind)
        self.dependencies = QListWidget(self); self.dependencies.setObjectName("TaskPlanDependencies")
        self.dependencies.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        self.predicate = QPlainTextEdit(self); self.predicate.setMaximumHeight(100)
        self.predicate.setObjectName("TaskPlanAdvancedPredicate")
        self.predicate.setPlaceholderText('高级：已有 CanonicalSceneStatePredicate JSON；基本人工复核/动作条件无需填写。')
        for label, field in (("任务名称", self.title), ("任务描述", self.description),
                ("所属里程碑", self.parent_choice), ("完成条件", self.completion),
                ("依赖任务（可多选）", self.dependencies), ("高级场景谓词声明", self.predicate)):
            fields.addRow(label, field)
        self.completion.currentIndexChanged.connect(self._completion_changed)
        skill_row = QHBoxLayout()
        self.skill_filter = QLineEdit(self)
        self.skill_filter.setPlaceholderText("搜索名称、编号或版本")
        self.skill_filter.setClearButtonEnabled(True)
        self.skill_filter.setObjectName("TaskPlanSkillSearch")
        self.skill = QComboBox(self)
        self.skill.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.skill_filter.textChanged.connect(self._filter_skills)
        skill_row.addWidget(self.skill_filter, 2)
        skill_row.addWidget(self.skill, 3)
        self._skills = []
        self.policy = QComboBox()
        self.policy.addItem("最多一次，结果不明需人工确认", "AT_MOST_ONCE")
        self.policy.addItem("重复执行结果一致，可重试", "IDEMPOTENT")
        self.policy.addItem("仅证实未生效后可重试", "RETRY_IF_CONFIRMED_UNAPPLIED")
        fields.addRow("已批准技能", skill_row)
        fields.addRow("中断对账", self.policy)
        self.skill.currentIndexChanged.connect(self.mark_dirty)
        self.policy.currentIndexChanged.connect(self.mark_dirty)
        row = QHBoxLayout(); root.addLayout(row)
        self.button(row, "添加里程碑", lambda: self.add_item("MILESTONE"), "AddTaskPlanMilestone")
        self.button(row, "添加子任务", lambda: self.add_item("SUBTASK"), "AddTaskPlanSubtask")
        self.button(row, "删除所选任务", self.remove_item, "RemoveTaskPlanItem")
        self.save_button = self.button(row, "保存计划", self.save_plan, "SaveTaskPlan")
        self.button(row, "查看 Brain 只读投影", self.preview, "PreviewTaskPlanContext")
        self.status = QLabel(self); self.status.setWordWrap(True); self.status.setObjectName("TaskPlanSaveStatus")
        root.addWidget(self.status)
        self.tree.currentItemChanged.connect(self._changed_item)
        for field in (self.goal_title, self.goal_description, self.title): field.textChanged.connect(self.mark_dirty)
        for field in (self.description, self.predicate): field.textChanged.connect(self.mark_dirty)
        self.dependencies.itemSelectionChanged.connect(self.mark_dirty)
        self.parent_choice.currentIndexChanged.connect(self.mark_dirty)
        self.completion.currentIndexChanged.connect(self.mark_dirty)
        self.reload_plans()
        selected = self.service.context.load().selections.get(ROLE_TASK_PLAN)
        if selected: self._load(selected)
        else: self.new_plan()

    def button(self, layout, text, method, name):
        button = QPushButton(text, self); button.setObjectName(name)
        button.clicked.connect(lambda: self.perform(method)); layout.addWidget(button)
        return button

    def perform(self, method):
        try: method()
        except (OSError, ValueError) as exc:
            self.status.setText("未完成：" + str(exc))
            QMessageBox.warning(self, "任务计划未完成", str(exc))

    def mark_dirty(self, *_):
        if not self.loading:
            self.dirty = True
            self.status.setText("未保存更改；尚未改变 Project 中的计划版本。")

    def _discard(self):
        return not self.dirty or QMessageBox.question(self, "未保存更改", "放弃当前未保存的计划更改？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def reject(self):
        if self._discard():
            self._close_brain()
            super().reject()

    def done(self, result):
        self._close_brain()
        super().done(result)

    def reload_plans(self, asset_id=""):
        self.plans.clear()
        current = self.service.context.load().selections.get(ROLE_TASK_PLAN)
        for a in self.service.plans():
            self.plans.addItem(a.display_name + (" · 当前计划" if a.asset_id == current else ""), a.asset_id)
        self.plans.setCurrentIndex(self.plans.findData(asset_id or current))

    def _load(self, asset_id):
        self.draft = self.service.load(asset_id).payload
        self._show()

    def _show(self):
        self.loading = True; self.current_id = ""
        if self.review_owner and (self.draft["revision"] or self.draft["plan_id"] != self.review_owner.template["plan_id"]):
            self.review_owner = None
        self.goal_title.setText(self.draft["goal"]["title"])
        self.goal_description.setText(self.draft["goal"]["description"])
        self._tree()
        self.loading = False
        if self.tree.currentItem() is not None:
            self._changed_item(self.tree.currentItem(), None)
        self.dirty = False
        self.status.setText(f"Plan {self.draft['plan_id']} · Revision {self.draft['revision']} · " +
            ("已保存（定义仍为 DRAFT，无执行权限）" if self.draft["revision"] else "未保存"))

    def review_draft(self, owner, draft):
        owner.check_review(draft)
        self.review_owner = owner
        self.registry = owner.registry
        self.draft = deepcopy(draft)
        self._show()
        self.mark_dirty()

    def new_plan(self):
        if not self._discard(): return
        self.reject_candidate()
        self.draft = new_task_plan(self.service.manifest.manifest.project_id)
        self._show()

    def open_plan(self):
        if self._discard() and self.plans.currentData():
            self.reject_candidate()
            self._load(self.plans.currentData())

    def _tree(self, select=""):
        self.tree.blockSignals(True); self.tree.clear(); nodes = {}
        for item in self.draft["items"]:
            node = QTreeWidgetItem([item["title"], COMPLETIONS[item["completion"]["kind"]]])
            node.setData(0, Qt.ItemDataRole.UserRole, item["item_id"]); nodes[item["item_id"]] = node
        for item in self.draft["items"]:
            node = nodes[item["item_id"]]
            if item["parent_id"]: nodes[item["parent_id"]].addChild(node)
            else: self.tree.addTopLevelItem(node)
        self.tree.expandAll(); self.tree.blockSignals(False)
        self.current_id = ""
        if select in nodes: self.tree.setCurrentItem(nodes[select])
        elif nodes: self.tree.setCurrentItem(next(iter(nodes.values())))
        else:
            self.title.clear(); self.description.clear(); self.dependencies.clear(); self.predicate.clear()
            self._load_skills({})

    def _load_skills(self, item):
        enabled = item.get("kind") == "SUBTASK"
        self.skill.setEnabled(enabled)
        self.skill_filter.setEnabled(enabled)
        self._skills = []
        if enabled and self.registry is not None:
            try:
                self._skills = [r for r in self.registry.synchronize(persist=False)["entries"]
                                if r["admission_state"] == "approved"]
            except (OSError, ValueError) as exc:
                self.status.setText(f"无法读取技能库，请重新载入计划。{exc}")
        self.skill_filter.clear()
        self._show_skills("", item.get("skill_binding"))

    def _filter_skills(self, text):
        self._show_skills(text.strip().casefold(), self.skill.currentData())

    def _show_skills(self, term, selected):
        self.skill.blockSignals(True)
        self.skill.clear()
        self.skill.addItem("未绑定")
        index = 0
        for row in self._skills:
            binding = {k: row[k] for k in ("capability_id", "revision")}
            text = f"{row['display_name']} · {row['capability_id']}@{row['revision']}"
            if selected == binding:
                index = self.skill.count()
            elif term not in text.casefold():
                continue
            self.skill.addItem(text, binding)
        if selected and not index:
            index = self.skill.count()
            self.skill.addItem(f"⚠ 已撤销或不可用 · {selected['capability_id']}@{selected['revision']}", selected)
        self.skill.setCurrentIndex(index)
        self.skill.blockSignals(False)

    def _flush(self):
        self.draft["goal"].update(title=self.goal_title.text(), description=self.goal_description.text())
        if not self.current_id: return
        item = next(i for i in self.draft["items"] if i["item_id"] == self.current_id)
        if self.skill.isEnabled() and self.skill.currentIndex() >= 0:
            if binding := self.skill.currentData():
                item["skill_binding"] = binding
            else:
                item.pop("skill_binding", None)
        if self.policy.isEnabled():
            from automation_studio.project_task_agenda import _item_reconciliation_policy
            value = self.policy.currentData()
            if value != _item_reconciliation_policy(item)["reversibility"]:
                policy = item.setdefault("parameters", {}).setdefault("reconciliation_policy", {})
                policy.update(reversibility=value, max_reconcile_retries=int(value != "AT_MOST_ONCE"))
        kind = self.completion.currentData(); completion = {"kind": kind}
        if kind in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"}: completion["predicate"] = json.loads(self.predicate.toPlainText())
        item.update(title=self.title.text(), description=self.description.toPlainText(),
            parent_id=self.parent_choice.currentData() or "", completion=completion,
            dependencies=[r.data(Qt.ItemDataRole.UserRole) for r in self.dependencies.selectedItems()])

    def _changed_item(self, node, previous):
        if self.loading or node is None: return
        try: self._flush()
        except (ValueError, OSError) as exc:
            self.tree.blockSignals(True); self.tree.setCurrentItem(previous); self.tree.blockSignals(False)
            QMessageBox.warning(self, "任务条件无效", str(exc)); return
        self.loading = True
        self.current_id = node.data(0, Qt.ItemDataRole.UserRole)
        item = next(i for i in self.draft["items"] if i["item_id"] == self.current_id)
        self.title.setText(item["title"]); self.description.setPlainText(item["description"])
        from automation_studio.project_task_agenda import _item_reconciliation_policy
        self.policy.setEnabled(item["kind"] == "SUBTASK")
        self.policy.setCurrentIndex(self.policy.findData(_item_reconciliation_policy(item)["reversibility"]))
        self._load_skills(item)
        self.parent_choice.clear(); self.parent_choice.addItem("目标（里程碑）", "")
        if item["kind"] == "SUBTASK":
            for i in self.draft["items"]:
                if i["kind"] == "MILESTONE": self.parent_choice.addItem(i["title"], i["item_id"])
        self.parent_choice.setEnabled(item["kind"] == "SUBTASK")
        self.parent_choice.setCurrentIndex(self.parent_choice.findData(item["parent_id"]))
        self.completion.setCurrentIndex(self.completion.findData(item["completion"]["kind"]))
        self.predicate.setPlainText(json.dumps(item["completion"]["predicate"], ensure_ascii=False, indent=2)
            if "predicate" in item["completion"] else "")
        self.dependencies.clear()
        for other in self.draft["items"]:
            if other["item_id"] == self.current_id: continue
            row = QListWidgetItem(other["title"], self.dependencies)
            row.setData(Qt.ItemDataRole.UserRole, other["item_id"])
            row.setSelected(other["item_id"] in item["dependencies"])
        self.loading = False

    def _completion_changed(self):
        kind = self.completion.currentData()
        self.predicate.setEnabled(kind in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"})
        # Only fill an empty field following an explicit choice in the editor.
        if not self.loading and kind == "ACTION_THEN_SCENE" and not self.predicate.toPlainText().strip():
            binding = self.skill.currentData()
            for row in self._skills:
                if binding == {k: row[k] for k in ("capability_id", "revision")}:
                    effect = row["effect_signature"]
                    if effect.get("scene_path") and "expected" in effect:
                        declaration = {"scene_path": effect["scene_path"], "operator": effect.get("operator") or "eq",
                                       "expected": effect["expected"], "require_fresh": True}
                        self.predicate.setPlainText(json.dumps(declaration, ensure_ascii=False))
                    break

    def add_item(self, kind):
        self._flush()
        parent = ""
        if kind == "SUBTASK":
            selected = next((i for i in self.draft["items"] if i["item_id"] == self.current_id), None)
            parent = (selected["item_id"] if selected["kind"] == "MILESTONE" else selected["parent_id"]) if selected else ""
            if not parent: raise ValueError("请先添加并选择所属里程碑。")
        item = {"item_id": "item_" + uuid4().hex, "kind": kind, "parent_id": parent,
            "title": "新里程碑" if kind == "MILESTONE" else "新子任务", "description": "",
            "dependencies": [], "completion": {"kind": "MANUAL_REVIEW"}}
        self.draft["items"].append(item); self._tree(item["item_id"]); self.mark_dirty()

    def remove_item(self):
        self._flush()
        removed = {self.current_id} | {i["item_id"] for i in self.draft["items"] if i["parent_id"] == self.current_id}
        self.draft["items"] = [i for i in self.draft["items"] if i["item_id"] not in removed]
        for i in self.draft["items"]: i["dependencies"] = [r for r in i["dependencies"] if r not in removed]
        self._tree(); self.mark_dirty()

    def save_plan(self):
        self._flush()
        if self.brain_busy: raise ValueError("请先等待或取消当前 Brain 请求。")
        if self.brain_candidate is not None:
            reviewed = deepcopy(self.draft)
            digest = _hash(reviewed)
            self._candidate_view(reviewed)
            answer = QMessageBox.question(self, "批准候选定义并保存（无执行授权）",
                f"候选 {self.brain_candidate.proposal_id}\n当前审阅草稿 {digest}\n"
                "已在原编辑器核对名称、完成条件和依赖？保存仍为 USER / DRAFT，不运行任务，不批准技能。")
            if answer != QMessageBox.StandardButton.Yes: return
            plan = self.brain_owner.approve(self.brain_candidate, reviewed, reviewed_hash=digest)
            self.brain_candidate = None
            self.save_button.setText("保存计划")
            self.brain_text.appendPlainText("用户批准保存成功；定义仍为 DRAFT。B2 须显式重载新版本，未自动执行。")
            self.reject_brain.setEnabled(False)
        else:
            if self.review_owner:
                self.review_owner.check_review(self.draft)
            else:
                from automation_studio.project_task_plan_proposal import validate_reviewed_bindings
                validate_reviewed_bindings(self.registry, self.draft)
            plan = self.service.save(self.draft, expected_revision=self.draft["revision"],
                expected_content_hash=self.draft["content_hash"])
        self.draft = plan.payload; self._show()
        self.reload_plans("task.plan." + self.draft["plan_id"])

    def select_plan(self):
        if self.dirty: raise ValueError("请先保存或放弃当前更改，再选择已保存的计划。")
        if not self.plans.currentData(): raise ValueError("请先保存或选择一个计划。")
        self.service.select(self.plans.currentData(), expected_context_revision=self.service.context.load().context_revision)
        self.reload_plans(self.plans.currentData())
        self.status.setText("当前 Project 计划已选择；Resident 下一次只读上下文将读取它，不启动推理或执行。")

    def preview(self):
        if self.dirty or self.draft["revision"] == 0: raise ValueError("请先保存计划。只读投影只展示正式已保存版本。")
        plan = self.service.load("task.plan." + self.draft["plan_id"])
        dialog = QDialog(self); dialog.setWindowTitle("Brain 只读计划投影 · 不发送云端"); dialog.resize(800, 550)
        layout = QVBoxLayout(dialog); text = QPlainTextEdit(dialog); text.setReadOnly(True)
        text.setPlainText(json.dumps(brain_source_fact_from_task_plan(plan).to_dict(), ensure_ascii=False, indent=2))
        layout.addWidget(text); dialog.exec()

    def _brain_ui(self, layout):
        from automation_studio.ui_qt.single_flight_read import SingleFlightRead
        self.brain_reader = SingleFlightRead(self)
        self.brain_reader.ready.connect(self._brain_ready)
        self.brain_reader.failed.connect(self._brain_failed)
        row = QHBoxLayout(); layout.addLayout(row)
        self.brain_goal = QLineEdit(self); self.brain_goal.setObjectName("TaskPlanBrainGoal")
        self.brain_goal.setPlaceholderText("本次规划/修订要求；仅发送所示计划投影，不含路径或私人数据")
        self.brain_mode = QComboBox(self)
        self.brain_mode.addItem("创建新计划", "CREATE"); self.brain_mode.addItem("修订当前已保存计划", "REVISE")
        self.brain_mode.setObjectName("TaskPlanBrainMode")
        row.addWidget(self.brain_goal, 1); row.addWidget(self.brain_mode)
        row = QHBoxLayout(); layout.addLayout(row)
        self.brain_providers = QComboBox(self); self.brain_providers.setObjectName("TaskPlanBrainProvider")
        row.addWidget(self.brain_providers, 1)
        self.button(row, "Brain Provider 配置…", self.configure_brain, "ConfigureTaskPlanBrain")
        self.ask_brain = self.button(row, "让 Brain 提出计划", self.request_brain, "ProposeTaskPlan")
        self.button(row, "取消请求", self.cancel_brain, "CancelTaskPlanProposal")
        self.reject_brain = self.button(row, "拒绝候选", self.reject_candidate, "RejectTaskPlanCandidate")
        self.reject_brain.setEnabled(False)
        self.cloud_consent = QCheckBox("仅授权本次目标、只读计划及能力摘要发送云端；不授权执行", self)
        self.cloud_consent.setObjectName("TaskPlanCloudConsent")
        layout.addWidget(self.cloud_consent)
        self.brain_providers.currentIndexChanged.connect(lambda *_: self.cloud_consent.setChecked(False))
        self.brain_text = QPlainTextEdit(self); self.brain_text.setReadOnly(True)
        self.brain_text.setMaximumHeight(150); self.brain_text.setObjectName("TaskPlanProposalReview")
        self.brain_text.setPlainText("Brain 候选未经审阅，不改变正式计划。首切片最多8项；未知能力/场景需人工确认，不产生执行或完成证据。")
        layout.addWidget(self.brain_text)
        self._ensure_brain()
        for row in self.brain_owner.host.diagnostics()["registered_identities"]:
            identity = (row["provider_id"], row["model_id"])
            self.brain_providers.addItem(" / ".join(identity), identity)
        self.brain_providers.setCurrentIndex(max(0, self.brain_providers.findData(("provider.deepseek.api", "deepseek-flash"))))

    def _ensure_brain(self):
        if self.brain_owner is not None: return
        from automation_studio.brain_provider_host import BrainProviderHost
        from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService
        from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
        host = BrainProviderHost.from_registry_file(Path(__file__).resolve().parents[3] / "config/resident_brain_provider_registry.json")
        self.brain_owner = ProjectTaskPlanProposalService(self.service, host,
            current_project_id=self.current_project_id,
            registry=self.registry or create_default_learned_capability_registry_repository())

    def configure_brain(self):
        if self.brain_busy: raise ValueError("请先结束当前请求。")
        from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost
        from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
        host = BoundedGoalModelProviderHost.from_registry_file(Path(__file__).resolve().parents[3] / "config/s3_brain_provider_registry.json")
        dialog = BrainProviderDialog(host, self.brain_providers.currentData(), self)
        if dialog.exec() == QDialog.Accepted:
            index = self.brain_providers.findData(dialog.identity())
            self.brain_providers.setCurrentIndex(index)
        self.cloud_consent.setChecked(False)

    def request_brain(self):
        if self.brain_busy: return
        if self.dirty: raise ValueError("请先保存或放弃未保存更改；Brain 只读取正式已保存计划。")
        self.reject_candidate()
        base = None
        if self.brain_mode.currentData() == "REVISE":
            if not self.draft["revision"]: raise ValueError("请先打开已保存计划。")
            base = self.service.load("task.plan." + self.draft["plan_id"])
        identity = self.brain_providers.currentData()
        if not identity: raise ValueError("没有可用的已注册 Provider。")
        spec = self.brain_owner.host.resolve(*identity)
        consent = self.cloud_consent.isChecked()
        self.cloud_consent.setChecked(False)
        if spec.network_scope == "OFFICIAL_HTTPS" and not consent:
            raise ValueError("本次云端计划投影尚未授权。")
        self.brain_owner.prepare(self.brain_goal.text(), base=base)
        self.brain_restore = deepcopy(self.draft)
        self.brain_before = deepcopy(base.payload if base else self.brain_owner.template)
        self.brain_busy = True; self.ask_brain.setEnabled(False)
        self._brain_editing(False)
        self.brain_text.setPlainText("正在请求未审阅候选；正式计划不变，界面继续响应。")
        self.brain_reader.request(lambda: self.brain_owner.generate(*identity, cloud_consent=consent))

    def _brain_ready(self, proposal):
        self.brain_busy = False; self.ask_brain.setEnabled(True)
        self._brain_editing(True)
        # Opening another draft while a request was active cancels its BE4 work.
        if self.brain_owner.session.cancellation_event.is_set():
            self._brain_failed(ValueError("B3_REQUEST_CANCELLED")); return
        self.brain_candidate = proposal
        self.draft = proposal.draft; self._show(); self.dirty = True
        self.save_button.setText("批准候选并保存…")
        self.reject_brain.setEnabled(True)
        self._candidate_view(self.draft)
        self.status.setText("UNREVIEWED：请在原编辑器查看/修改任务和依赖，再明确批准保存。")

    def _candidate_view(self, draft):
        evidence = self.brain_candidate.evidence
        def content(value): return json.dumps({k: value[k] for k in ("goal", "items")}, ensure_ascii=False, indent=2).splitlines()
        diff = "\n".join(unified_diff(content(self.brain_before), content(draft), fromfile="原计划", tofile="当前待审草稿", lineterm=""))
        result = evidence["provider_result"]
        self.brain_text.setPlainText(f"UNREVIEWED · {result['provider_id']} / {result['model_id']}\n"
            f"Request {self.brain_candidate.proposal_id}\n候选Hash {evidence['candidate_hash']}\n"
            f"Project {draft['project_id']} · Plan {draft['plan_id']} · 基线Revision {draft['revision']}\n"
            f"基线Hash {evidence['base_plan_hash']}\n"
            f"待审有效期至 {self.brain_owner.session.created_at_ms + self.brain_owner.session.policy.max_elapsed_ms} (Unix ms)\n"
            f"本次目标：{evidence['request']['goal_summary']}\n说明：{evidence['explanation']}\n"
            f"不确定项：{json.dumps(evidence['uncertainties'], ensure_ascii=False)}\n\n{diff}")

    def _brain_failed(self, exc):
        self.brain_busy = False; self.ask_brain.setEnabled(True)
        self._brain_editing(True)
        self.brain_text.setPlainText("未获得可审阅候选：" + str(exc) + "\n正式计划未改变。")

    def cancel_brain(self):
        if self.brain_owner is not None: self.brain_owner.cancel()

    def reject_candidate(self):
        if self.brain_busy:
            self.cancel_brain()
        if self.brain_candidate is not None:
            self.brain_owner.reject(); self.brain_candidate = None
            self.draft = deepcopy(self.brain_restore); self._show()
            self.save_button.setText("保存计划")
            self.reject_brain.setEnabled(False)
            self.brain_text.appendPlainText("REJECTED：正式计划未改变。")

    def _close_brain(self):
        if self.brain_owner is not None: self.brain_owner.cancel()
        self.brain_reader.close()

    def _brain_editing(self, enabled):
        for field in (self.goal_title, self.goal_description, self.tree, self.title, self.description,
                      self.parent_choice, self.completion, self.dependencies, self.predicate, self.plans,
                      self.brain_mode, self.brain_goal, self.brain_providers, self.cloud_consent):
            field.setEnabled(enabled)
        for name in ("NewTaskPlan", "OpenTaskPlan", "SelectCurrentTaskPlan", "AddTaskPlanMilestone",
                     "AddTaskPlanSubtask", "RemoveTaskPlanItem", "SaveTaskPlan"):
            self.findChild(QPushButton, name).setEnabled(enabled)
        if enabled: self._completion_changed()
