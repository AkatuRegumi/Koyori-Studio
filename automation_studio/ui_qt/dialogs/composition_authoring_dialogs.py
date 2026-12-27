"""Normal editor surfaces over existing resource and Saved Blueprint contracts."""
from copy import deepcopy
import json
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QPlainTextEdit, QTableWidget, QTableWidgetItem,
    QComboBox, QPushButton, QDialogButtonBox, QListWidget, QListWidgetItem,
    QMessageBox, QCheckBox, QSpinBox, QHBoxLayout, QFormLayout, QLineEdit, QTabWidget, QWidget,
)
from automation_studio.composition_resource_authoring import (
    POLICIES, inspect_composition_resources, rebind_input_policy, reuse_equivalent_resources,
)
from automation_studio.blueprint_execution_budget import analyze_saved_execution_budget, saved_run_timeout_ms, HARD_LIMIT
from automation_studio.bounded_cycle_gate import BOUNDED_CYCLE_GATE_OP
from automation_studio.nodes import default_registry
from automation_studio.nodes.param_validation import validate_param_value_diagnostics
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.supervised_desktop_io import SupervisedDesktopIOError, inspect_bound_supervised_policy


_POLICY_LABELS = {
    "capture_scope": "捕获 / 授权范围", "window_binding_id": "已保存窗口绑定（不是当前 Lease）",
    "target_role": "产品目标角色", "monitor_index": "显示器", "allowed_actions": "允许的输入 / 语义动作",
    "allowed_coordinate_spaces": "允许坐标空间", "max_actions": "输入次数上限",
    "max_dispatches": "派发次数上限", "max_total_duration_ms": "总时长上限 ms",
    "max_press_ms": "单次按压上限 ms", "max_actions_per_second": "每秒次数上限",
    "max_action_burst": "突发次数上限", "max_target_age_ms": "目标证据最大年龄 ms",
    "require_fresh_action_target": "要求新鲜目标", "allow_human_takeover": "允许人工接管",
    "require_emergency_stop": "原紧急停止配置", "require_foreground_activation": "原前台配置",
}


def _policy_summary(resource):
    return "\n".join(f"{label}：{json.dumps(resource.value[key], ensure_ascii=False)}"
                     for key, label in _POLICY_LABELS.items() if key in resource.value)


class CompositionResourcesDialog(QDialog):
    def __init__(self, project, registry, source_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("组合资源检查 / 整理")
        self.resize(1050, 780)
        self.registry, self.source_path = registry, source_path
        self.candidate = deepcopy(project)
        self.original = deepcopy(project)
        self.requires_unique_policy = False
        self.open_resource_id = ""
        layout = QVBoxLayout(self)
        hint = QLabel("查看当前文件及子定义的有效资源、依赖和来源。OutputTransport 按消费者绑定，多个通道不等于冲突。\n"
                      "策略整理仅改当前文档；不写共享子文件、不产生执行授权。不同目标或扩大许可的策略不能在此合并。")
        hint.setWordWrap(True); layout.addWidget(hint)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["资源 / 所属实例", "正式类型", "依赖", "等价复用 / 身份"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.currentCellChanged.connect(self._detail)
        layout.addWidget(self.table)
        self.details = QPlainTextEdit(); self.details.setReadOnly(True)
        layout.addWidget(self.details)
        self.target = QComboBox()
        self.target.addItem("选择当前文档内要保留的正式策略…", "")
        for resource in project.resources:
            if resource.resource_type in POLICIES:
                self.target.addItem(f"{resource.name or resource.id} · {resource.id}", resource.id)
        self.target.currentIndexChanged.connect(self._refresh_policy_sources)
        layout.addWidget(self.target)
        self.sources = QListWidget(); self.sources.setMaximumHeight(85)
        layout.addWidget(QLabel("明确选择要被替换并移除的源策略：")); layout.addWidget(self.sources)
        self.consumers = QListWidget(); self.consumers.setMaximumHeight(105)
        layout.addWidget(QLabel("明确选择消费者 / 资源节点 / 实例（未选择者仍依赖旧策略时整次拒绝）："))
        layout.addWidget(self.consumers)
        for node in project.nodes:
            item = QListWidgetItem(f"{node.title or node.id} · {node.spec} · {node.id}")
            item.setData(Qt.UserRole, node.id); item.setCheckState(Qt.Checked); self.consumers.addItem(item)
        for instance in project.subblueprint_instances:
            item = QListWidgetItem("子实例 · " + instance.instance_id)
            item.setData(Qt.UserRole, instance.instance_id); item.setCheckState(Qt.Checked); self.consumers.addItem(item)
        row = QHBoxLayout()
        self.reuse = QPushButton("预览复用完全等价资源")
        self.reuse.clicked.connect(self._reuse)
        self.rebind = QPushButton("预览策略重绑定")
        self.rebind.clicked.connect(self._rebind)
        row.addWidget(self.reuse); row.addWidget(self.rebind); layout.addLayout(row)
        self.inspect_original = QPushButton("在现有资源详情中查看 / 编辑选中资源")
        self.inspect_original.clicked.connect(self._open_original)
        layout.addWidget(self.inspect_original)
        self.status = QLabel("未更改当前蓝图。关闭或取消均为零写入。")
        self.status.setWordWrap(True); layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用到当前蓝图")
        buttons.accepted.connect(self._accept_checked); buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._render()
        self.sources.itemChanged.connect(self._invalidate_preview)
        self.consumers.itemChanged.connect(self._invalidate_preview)

    def _render(self):
        try:
            self.facts = inspect_composition_resources(self.candidate, self.registry, self.source_path)
        except Exception as exc:
            self.candidate = deepcopy(self.original)
            self.requires_unique_policy = False
            self.rows = []
            self.table.setRowCount(0)
            self.details.setPlainText("无法检查当前组合依赖；未修改蓝图：\n" + str(exc))
            self.status.setText("依赖不可用，旧预览已丢弃。请先修复原定义后重新检查。")
            return False
        self.rows = self.facts["resources"]
        self.table.setRowCount(len(self.rows))
        for index, resource in enumerate(self.rows):
            texts = [resource.id, resource.resource_type, ", ".join(self.facts["dependencies"].get(resource.id, [])),
                     self.facts["aliases"].get(resource.id, resource.id)]
            for col, text in enumerate(texts):
                self.table.setItem(index, col, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.details.setPlainText("有效策略数：" + str(self.facts["policy_count"]) +
            "\nOutputTransport 按消费者回读：\n" + json.dumps(self.facts["output_consumers"], ensure_ascii=False, indent=2) +
            "\n冲突（如有）：\n" + "\n".join(self.facts["issues"]))
        return True

    def _detail(self, row, *_):
        if 0 <= row < len(getattr(self, "rows", [])):
            resource = self.rows[row]
            self.details.setPlainText(f"{resource.id} · {resource.resource_type}\n"
                + _policy_summary(resource) + "\n\n" +
                "完整正式事实（包括目标窗口、许可动作、坐标空间、预算、新鲜度等）：\n" +
                json.dumps(resource.value, ensure_ascii=False, indent=2) + "\n来源：\n" +
                json.dumps(self.facts["origins"].get(resource.id, []), ensure_ascii=False, indent=2))

    def _refresh_policy_sources(self):
        self.sources.blockSignals(True)
        self.sources.clear()
        for resource in self.original.resources:
            if resource.resource_type in POLICIES and resource.id != self.target.currentData():
                item = QListWidgetItem(f"{resource.name or resource.id} · {resource.id}")
                item.setData(Qt.UserRole, resource.id); item.setCheckState(Qt.Unchecked); self.sources.addItem(item)
        self.sources.blockSignals(False)
        self._invalidate_preview()

    def _invalidate_preview(self, *_):
        self.candidate = deepcopy(self.original)
        self.requires_unique_policy = False
        if not self._render():
            return
        self.status.setText("选择已变化，旧预览已清除。请重新预览；尚未修改蓝图。")

    @staticmethod
    def _checked(widget):
        return [widget.item(i).data(Qt.UserRole) for i in range(widget.count()) if widget.item(i).checkState() == Qt.Checked]

    def _reuse(self):
        try:
            candidate = reuse_equivalent_resources(self.candidate)
        except Exception as exc:
            self._invalidate_preview()
            self.status.setText("未应用：" + str(exc)); return
        self.candidate = candidate
        if not self._render():
            return
        self.status.setText("等价复用预览完成，尚未修改蓝图；点应用才提交一次可撤销编辑。")

    def _open_original(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.rows):
            return
        key = self.rows[row].id
        if key not in {r.id for r in self.original.resources}:
            self.status.setText("这是共享子定义资源，请从该实例打开原定义后使用同一资源详情；父文件不会代写子文件。")
            return
        self.open_resource_id = key
        self.reject()  # discard dialog preview before opening the existing editor

    def _rebind(self):
        try:
            candidate = rebind_input_policy(self.original, target_id=self.target.currentData(),
                remove_ids=self._checked(self.sources), selected_consumers=self._checked(self.consumers),
                registry=self.registry, source_path=self.source_path)
        except Exception as exc:
            self._invalidate_preview()
            self.status.setText("未应用：" + str(exc)); return
        self.candidate = candidate
        if not self._render():
            return
        self.requires_unique_policy = True
        selected = next(r for r in self.original.resources if r.id == self.target.currentData())
        comparison = ["要保留的正式策略：" + selected.id, _policy_summary(selected)]
        for old in self.original.resources:
            if old.id in self._checked(self.sources):
                comparison.extend(["\n将被替换并移除的策略：" + old.id, _policy_summary(old)])
        comparison.append("\nOutputTransport 未按全局数量裁决，仍由各消费者正式绑定。")
        self.details.setPlainText("\n".join(comparison))
        self.status.setText("策略重绑定预览完成：保留 " + str(self.target.currentData()) +
            "；替换并移除 " + ", ".join(self._checked(self.sources)) + "。尚未修改蓝图。")

    def _accept_checked(self):
        if self.candidate.to_dict() == self.original.to_dict():
            self.reject(); return
        if QMessageBox.question(self, "确认资源配置修改", self.status.text() +
            "\n这仅改变作者配置，后续真实运行仍需原 Admission、窗口、权限及 InputOwnership。是否应用？") == QMessageBox.Yes:
            self.accept()


class ExecutionBudgetDialog(QDialog):
    def __init__(self, project, source_path, parent=None, *, registry=None, live_test_enabled=False):
        super().__init__(parent)
        self.setWindowTitle("运行配置与预算")
        self.resize(850, 590)
        self.project, self.source_path = project, source_path
        self.registry = registry or default_registry()
        self.candidate = project
        self.open_resource_id = ""
        self.policy_duration_ms = None
        layout = QVBoxLayout(self)
        mode = QLabel(
            f"输入实测开关：{'开启' if live_test_enabled else '关闭'}。运行方式由启动入口选择，真实输入仍需单独授权。"
            f"\n蓝图保存的真实观察设置：{'开启' if project.settings.get('real_perception') else '关闭'}。"
        )
        mode.setWordWrap(True)
        layout.addWidget(mode)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        overview_page = QWidget()
        overview = QVBoxLayout(overview_page)
        tabs.addTab(overview_page, "整次运行")
        form = QFormLayout()
        overview.addLayout(form)
        self.execution_scope = QComboBox()
        self.execution_scope.addItem("绑定窗口（WINDOW）", "WINDOW")
        self.execution_scope.addItem("指定显示器（DISPLAY）", "DISPLAY")
        self.execution_scope.addItem("整个虚拟桌面（DESKTOP）", "DESKTOP")
        scope = str(project.settings.get("execution_scope", "WINDOW")).strip().upper()
        self.execution_scope.setCurrentIndex(max(0, self.execution_scope.findData(scope)))
        self.execution_scope.setToolTip(
            "显示器和桌面实测需要匹配的捕获源、受监督输入策略和前台桌面输出。人工键鼠会接管并终止本次运行。"
        )
        form.addRow("执行作用域", self.execution_scope)
        self.continuous = QCheckBox("持续运行")
        self.continuous.setChecked(project.settings.get("run_budget_mode") == "continuous")
        self.continuous.setToolTip("累计步数只作统计。两次实际协作等待之间仍受步数限制，运行超时和输入授权独立生效。")
        form.addRow("运行模式", self.continuous)
        self.initial_timeout_ms = saved_run_timeout_ms(project.settings)
        self.timeout_enabled = QCheckBox("限制整次运行时长")
        self.timeout_enabled.setChecked(self.initial_timeout_ms > 0)
        seconds, millis = divmod(self.initial_timeout_ms, 1000)
        self.timeout_seconds = QLineEdit(f"{seconds}.{millis:03d}".rstrip("0").rstrip(".") if millis else str(seconds))
        self.timeout_seconds.setPlaceholderText("例如 3600 秒 = 1 小时")
        self.timeout_seconds.setEnabled(self.timeout_enabled.isChecked())
        self.timeout_enabled.toggled.connect(self.timeout_seconds.setEnabled)
        form.addRow("运行超时", self.timeout_enabled)
        form.addRow("时长（秒，可到毫秒）", self.timeout_seconds)
        self.automatic = QCheckBox()
        self.continuous.toggled.connect(self._update_automatic_budget_label)
        self._update_automatic_budget_label(self.continuous.isChecked())
        self.automatic.setChecked("max_steps" not in project.settings)
        self.steps = QSpinBox()
        self.steps.setRange(1, HARD_LIMIT)
        raw = project.settings.get("max_steps", 100)
        valid = isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= HARD_LIMIT
        self.steps.setValue(raw if valid else 100)
        if not valid:
            overview.addWidget(QLabel("已保存的步数预算无效，请重新选择再应用。"))
        self.steps.setEnabled(not self.automatic.isChecked())
        self.automatic.toggled.connect(lambda checked: self.steps.setEnabled(not checked))
        form.addRow("Runner 步数", self.automatic)
        self.steps_label = QLabel()
        form.addRow(self.steps_label, self.steps)
        self._update_automatic_budget_label(self.continuous.isChecked())
        preview = QPushButton("更新预算分析")
        preview.clicked.connect(self._refresh_analysis)
        overview.addWidget(preview)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        overview.addWidget(self.report, 1)

        loops_page = QWidget()
        loops_layout = QVBoxLayout(loops_page)
        tabs.addTab(loops_page, "循环闸门")
        loop_hint = QLabel("双击数值编辑当前蓝图的闸门。时间从首次到达该闸门起计，0 表示不限制循环时长（正数最高支持 24 小时 / 86,400,000 毫秒）。"
                           "\n派发数按 Runner 的正式派发回执计数，0 表示零派发额度。共享子蓝图请打开原定义修改。")
        loop_hint.setWordWrap(True)
        loops_layout.addWidget(loop_hint)
        self.gate_params = {param.name: param for param in self.registry.get("orchestrator.bounded_cycle_gate").params
                            if param.name in ("max_cycles", "max_elapsed_ms", "max_dispatches")}
        self.gates = QTableWidget(0, 5)
        self.gates.setHorizontalHeaderLabels(["节点", "最大周期数", "最长循环（毫秒）", "最大派发数", "派发结束条件"])
        self.gates.horizontalHeader().setStretchLastSection(True)
        loops_layout.addWidget(self.gates)
        self.local_gate_ids = []
        for node in project.nodes:
            if node.enabled and node.spec == "orchestrator.bounded_cycle_gate":
                self.local_gate_ids.append(node.id)
                self._add_gate(f"{node.title or node.id} ({node.id})", node.params, editable=True)

        policy_page = QWidget()
        policy_layout = QVBoxLayout(policy_page)
        tabs.addTab(policy_page, "真实输入预算")
        self.policy_summary = QPlainTextEdit()
        self.policy_summary.setReadOnly(True)
        policy_layout.addWidget(self.policy_summary)
        policy_row = QHBoxLayout()
        self.policy_resources = QComboBox()
        self.open_policy = QPushButton("关闭并编辑所选策略")
        self.open_policy.setToolTip("在现有资源详情中编辑。此操作不应用对话框中尚未提交的修改。")
        self.open_policy.clicked.connect(self._open_policy_editor)
        policy_row.addWidget(self.policy_resources, 1)
        policy_row.addWidget(self.open_policy)
        policy_layout.addLayout(policy_row)
        self.shared_gates = []
        self._load_compiled_budgets()

        self.preview_status = QLabel()
        self.preview_status.setWordWrap(True)
        layout.addWidget(self.preview_status)
        for signal in (self.continuous.toggled, self.automatic.toggled, self.steps.valueChanged, self.timeout_enabled.toggled,
                       self.timeout_seconds.textChanged, self.gates.itemChanged):
            signal.connect(self._mark_preview_stale)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用到当前蓝图")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh_analysis()

    def _add_gate(self, title, params, *, editable):
        row = self.gates.rowCount()
        self.gates.insertRow(row)
        dispatch_completion = params.get("complete_on_dispatch_budget")
        values = [title, *(params.get(name, spec.default) for name, spec in self.gate_params.items()),
                  "达到正额度即走完成分支" if dispatch_completion else "超过额度走失败分支"]
        for col, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if not editable or col in (0, 4):
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.gates.setItem(row, col, item)

    def _load_compiled_budgets(self):
        backing_ids = set()
        try:
            plan = compile_blueprint_v2_to_runtime_plan(self.project, self.registry, source_path=self.source_path)
        except Exception as exc:
            text = f"当前蓝图无法编译，子蓝图闸门和已绑定策略暂无法确认。\n{exc}"
        else:
            for node in plan.nodes:
                if node.enabled and node.op == BOUNDED_CYCLE_GATE_OP and node.provenance.get("instance_path"):
                    self._add_gate(f"{node.id}（共享子蓝图）", node.params, editable=False)
                    self.shared_gates.append((node.id, node.params))
            try:
                binding = inspect_bound_supervised_policy(plan)
            except SupervisedDesktopIOError as exc:
                text = f"输入策略无法确定。\n{exc}"
                backing_ids.add(exc.diagnostics.get("backing_resource_id"))
                backing_ids.update(row.get("backing_resource_id") for row in exc.diagnostics.get("wrappers", []))
            else:
                text = "未发现绑定到监督式输入节点的策略资源。"
                if binding is not None:
                    policy, authority = binding
                    self.policy_duration_ms = policy.max_total_duration_ms
                    backing_ids.update(authority["backing_resource_ids"])
                    resources = ", ".join(authority["backing_resource_ids"] or authority["wrapper_resource_ids"])
                    text = (f"{policy.policy_id}\n来源：{resources}"
                            f"\n策略最长输入时长：{self._duration(policy.max_total_duration_ms)}"
                            f"\n最大动作数：{policy.max_actions:,} 次"
                            f"\n持续速率：{policy.max_actions_per_second} 次/秒"
                            f"\n突发额度：{policy.max_action_burst} 次")
        self.policy_summary.setPlainText(text + "\n\n实际授权可能更短。输入预算耗尽后，后续输入受限；Run 如何结束由蓝图路由决定。"
                                        "\n共享策略请在原定义的资源详情中编辑。")
        for resource in self.project.resources:
            if resource.id in backing_ids:
                self.policy_resources.addItem(f"{resource.name or resource.id} ({resource.id})", resource.id)
        self.open_policy.setEnabled(self.policy_resources.count() > 0)
        self.policy_resources.setEnabled(self.policy_resources.count() > 0)
        self.gates.resizeColumnsToContents()

    def _open_policy_editor(self):
        self.open_resource_id = self.policy_resources.currentData()
        self.reject()

    def max_steps(self):
        return None if self.automatic.isChecked() else self.steps.value()

    def _update_automatic_budget_label(self, continuous):
        self.automatic.setText(
            f"使用默认无等待防空转窗口（{HARD_LIMIT:,} 步；累计总步数不限）"
            if continuous
            else "按蓝图控制流自动推导"
        )
        if hasattr(self, "steps_label"):
            self.steps_label.setText(
                f"单段无等待步数保护（1..{HARD_LIMIT:,}）"
                if continuous
                else f"手动总步数上限（硬上限 {HARD_LIMIT:,}）"
            )

    def _timeout_ms(self):
        if not self.timeout_enabled.isChecked():
            return 0
        text = self.timeout_seconds.text().strip()
        if re.fullmatch(r"[0-9]+(?:\.[0-9]{1,3})?", text):
            seconds, _, fraction = text.partition(".")
            value = int(seconds) * 1000 + int(fraction.ljust(3, "0"))
            if value > 0 and saved_run_timeout_ms({"run_timeout_ms": value}) == value:
                return value
        raise ValueError("整次运行超时请输入正数秒，最多三位小数；取消勾选可不设置超时。")

    def _edited_project(self):
        timeout_ms = self._timeout_ms()
        candidate = deepcopy(self.project)
        scope = self.execution_scope.currentData()
        if scope != "WINDOW" or candidate.settings.get("execution_scope") == "WINDOW":
            candidate.settings["execution_scope"] = scope
        else:
            candidate.settings.pop("execution_scope", None)
        if self.continuous.isChecked():
            candidate.settings["run_budget_mode"] = "continuous"
        elif candidate.settings.get("run_budget_mode") == "continuous":
            candidate.settings.pop("run_budget_mode")
        steps = self.max_steps()
        if steps is None:
            candidate.settings.pop("max_steps", None)
        else:
            candidate.settings["max_steps"] = steps
        if timeout_ms != self.initial_timeout_ms:
            if timeout_ms:
                candidate.settings["run_timeout_ms"] = timeout_ms
            else:
                candidate.settings.pop("run_timeout_ms", None)
        nodes = {node.id: node for node in candidate.nodes}
        for row, node_id in enumerate(self.local_gate_ids):
            node = nodes[node_id]
            for col, (name, spec) in enumerate(self.gate_params.items(), start=1):
                try:
                    value = int(self.gates.item(row, col).text())
                except ValueError:
                    raise ValueError(f"{node_id} 的 {spec.label} 必须是整数。") from None
                issues = validate_param_value_diagnostics(spec, value)
                if issues:
                    raise ValueError(f"{node_id} · {spec.label}：{issues[0].message}")
                current = node.params.get(name, spec.default)
                if type(current) is not int or value != current:
                    node.params[name] = value
        return candidate, timeout_ms

    @staticmethod
    def _duration(ms):
        seconds, millis = divmod(ms, 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        parts = [f"{value} {unit}" for value, unit in ((hours, "小时"), (minutes, "分钟")) if value]
        if seconds or millis or not parts:
            parts.append(f"{seconds}.{millis:03d} 秒" if millis else f"{seconds} 秒")
        return " ".join(parts)

    def _mark_preview_stale(self, *_):
        self.preview_status.setText("有未分析的调整。点击「整次运行 → 更新预算分析」查看当前配置的关系。")

    def _refresh_analysis(self):
        try:
            candidate, timeout = self._edited_project()
        except ValueError as exc:
            self.preview_status.setText(str(exc))
            return
        lines = ["整次运行超时：" + (self._duration(timeout) if timeout else "未设置")]
        steps = self.max_steps()
        if self.continuous.isChecked():
            steps = steps if steps is not None else HARD_LIMIT
            lines.append(
                f"持续运行：累计总步数不限（累计步数只作统计），仅在连续 {steps:,} 步未发生协作等待时触发防空转保护。"
            )
        else:
            try:
                report = analyze_saved_execution_budget(candidate, self.source_path, self.registry)
            except Exception as exc:
                lines.append(f"无法完成静态分析：{exc}")
            else:
                if steps is None and report.required <= HARD_LIMIT:
                    steps = report.required
                elif steps is None:
                    lines.append(f"自动预算超过 {HARD_LIMIT:,} 步，Canonical Run 会拒绝启动。")
                elif report.required > steps and report.source == "CONSERVATIVE_SCC_CONTROL_FLOW":
                    lines.append("保守估计高于手动步数，部分路径可能先耗尽 Runner 步数。")
                lines.append(report.describe())
            if steps is not None:
                lines.insert(1, f"应用后的 Workbench 有效步数：{steps:,} / 硬上限 {HARD_LIMIT:,}")
        if self.policy_duration_ms is not None:
            lines.append(f"已绑定输入策略时长：{self._duration(self.policy_duration_ms)}（各自独立计时）")
            if self.continuous.isChecked() and timeout == 0:
                lines.append(
                    f"⚠ 注意：持续运行已关闭整次超时，但已绑定真实输入策略时长为 {self._duration(self.policy_duration_ms)}，"
                    "到期后后续真实输入会受策略限制（可在「真实输入预算」查看或调整）。"
                )
        gates = [(node.id, node.params) for node in candidate.nodes if node.id in self.local_gate_ids]
        for node_id, params in gates + self.shared_gates:
            cycles = params.get("max_cycles", self.gate_params["max_cycles"].default)
            elapsed = params.get("max_elapsed_ms", self.gate_params["max_elapsed_ms"].default)
            lines.append(f"{node_id}：循环时限 " + (self._duration(elapsed) if elapsed else "未设置"))
            if self.continuous.isChecked() and timeout == 0 and elapsed > 0:
                lines.append(
                    f"⚠ 注意：{node_id} 仍启用了内部循环时限（{self._duration(elapsed)}），到期会按循环时间预算结束；"
                    "如需长时持续运行，请在「循环闸门」将其设为 0。"
                )
            if not self.continuous.isChecked() and (cycles > HARD_LIMIT or (steps is not None and cycles > steps)):
                lines.append(f"{node_id}：{cycles:,} 个周期仅计闸门就超过 Runner 步数预算，无法跑满。")
            if 0 < timeout < elapsed:
                lines.append(f"{node_id}：循环时限长于整次运行超时，时间额度无法用满。")
        lines.append("实际先触发哪项预算取决于运行路径。多个循环时限不能相加，静态步数是保守估计。")
        self.report.setPlainText("\n".join(lines))
        self.preview_status.clear()

    def accept(self):
        try:
            self.candidate, _ = self._edited_project()
        except ValueError as exc:
            self.preview_status.setText(str(exc))
            return
        super().accept()
