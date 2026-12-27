"""Workbench editor for a conditional branch and its canonical child routes."""

from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QLabel, QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from automation_studio.blueprint_v2 import BlueprintV2Watcher
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring, ExecPort
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_HANDOFF_ACTION, GLOBAL_WATCHER_HANDOFF_OPS
from automation_studio.nodes.task_flow import DEFAULT_HANDOFF_SPEC


_CONDITION_PARAMS = frozenset({
    "threshold", "timeout", "interval", "stable_hits", "cooldown",
    "rearm_on_disappear", "scope", "scope_policy", "expected_state",
})


class ConditionalTaskDialog(QDialog):
    def __init__(self, graph: ConditionalTaskAuthoring, selected_node_id: str, parent=None):
        super().__init__(parent)
        self.graph = graph
        self.candidate = None
        self.setWindowTitle("条件任务卡片")
        self.resize(780, 700)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "在画布放好条件、默认行为和退出节点，并插入或封装一个子蓝图。"
            "卡片修改正式节点参数和执行线，保存后可在画布再编辑。"
            "可选择到达时判断，或在默认行为运行时由 Watcher 监听。"
            "观察判断通过与外部效果 VERIFIED 分别记录。"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        setup = QFormLayout()
        layout.addLayout(setup)
        self.trigger = QComboBox()
        for node_id in graph.conditions:
            self.trigger.addItem(f"{graph.labels[node_id]} [{node_id}]", node_id)
        if selected_node_id in graph.conditions:
            self.trigger.setCurrentIndex(self.trigger.findData(selected_node_id))
        setup.addRow("触发条件", self.trigger)
        self.trigger_mode = QComboBox()
        self.trigger_mode.addItem("执行流到达时判断", "flow")
        self.trigger_mode.addItem("正式 Watcher 监听触发", "watcher")
        setup.addRow("触发模式", self.trigger_mode)
        self.child = QComboBox()
        for instance_id in graph.child_inputs:
            self.child.addItem(f"{graph.labels[instance_id]} [{instance_id}]", instance_id)
        setup.addRow("执行子蓝图", self.child)
        self.handoff = QComboBox()
        self.handoff.addItem("直接执行", "")
        for node in graph.nodes.values():
            if node.spec == DEFAULT_HANDOFF_SPEC:
                self.handoff.addItem(f"{node.title or '让出默认行为'} [{node.id}]", node.id)
        self.handoff.setToolTip("选择已连接默认行为在途身份的让出节点。子蓝图的出口可连接条件任务返回节点。")
        setup.addRow("默认行为交接", self.handoff)

        area = QScrollArea()
        area.setWidgetResizable(True)
        self.body = QWidget()
        self.details = QVBoxLayout(self.body)
        area.setWidget(self.body)
        layout.addWidget(area)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        self.apply_button = buttons.button(QDialogButtonBox.Apply)
        self.apply_button.setText("编译并应用")
        self.apply_button.clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.trigger.currentIndexChanged.connect(self._select_trigger)
        self.trigger_mode.currentIndexChanged.connect(self._load_details)
        self.child.currentIndexChanged.connect(self._load_details)
        self.handoff.currentIndexChanged.connect(self._load_details)
        self._select_trigger()

    def _select_trigger(self):
        node_id = self.trigger.currentData()
        condition = self.graph.conditions.get(node_id)
        self.saved_watchers = [
            row for row in self.graph.project.watchers
            if row.action == GLOBAL_WATCHER_HANDOFF_ACTION and row.watch_node == node_id
        ]
        self.saved_watcher = next(iter(self.saved_watchers), None)
        self.trigger_mode.blockSignals(True)
        self.trigger_mode.setCurrentIndex(1 if self.saved_watcher else 0)
        self.trigger_mode.blockSignals(False)
        gate = ""
        if condition:
            try:
                route = ((self.saved_watcher.target_node, "exec_in") if self.saved_watcher
                         else self.graph.route(condition[1]))
                if route and route[1] == "exec_in" and self.handoff.findData(route[0]) > 0:
                    gate = route[0]
                    route = self.graph.route((gate, "released"))
            except ValueError:
                route = None  # The details area reports ambiguous routes.
            if route and route[0] in self.graph.child_inputs:
                self.child.blockSignals(True)
                self.child.setCurrentIndex(self.child.findData(route[0]))
                self.child.blockSignals(False)
        self.handoff.blockSignals(True)
        self.handoff.setCurrentIndex(self.handoff.findData(gate))
        self.handoff.blockSignals(False)
        self._load_details()

    def _group(self, title):
        group = QGroupBox(title)
        form = QFormLayout(group)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.details.addWidget(group)
        return group, form

    @staticmethod
    def _choices(options, current, *, empty="保持未连接"):
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(22)
        if empty:
            combo.addItem(empty, None)
        if current is not None and current not in options and empty:
            combo.addItem(f"{current[0]}.{current[1]}（保留当前连线）", current)
        for value, label in options.items():
            combo.addItem(label, value)
        index = next((row for row in range(combo.count()) if combo.itemData(row) == current), -1)
        if index >= 0:
            combo.setCurrentIndex(index)
        return combo

    def _link(self, form, label, source, options=None, *, required=False):
        current = self.graph.route(source)
        combo = self._choices(
            self.graph.inputs if options is None else options, current,
            empty="请选择目标…" if required else "保持未连接",
        )
        form.addRow(label, combo)
        self.links[source] = combo
        return combo

    @staticmethod
    def _clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _load_details(self):
        self._clear(self.details)
        self.links: dict[ExecPort, QComboBox] = {}
        self.check_links: dict[ExecPort, QComboBox] = {}
        self.parameter_edits = []
        self.check_parameter_edits = []
        self.apply_button.setEnabled(False)
        node_id, child_id = self.trigger.currentData(), self.child.currentData()
        if node_id is None or child_id is None:
            self.status.setText("需要一个可映射的条件节点和一个具有执行入口与出口的正式子蓝图。")
            return
        _, matched, missed = self.graph.conditions[node_id]
        gate = self.handoff.currentData()
        watcher_mode = self.trigger_mode.currentData() == "watcher"
        if len(self.saved_watchers) > 1:
            self.status.setText("该观察节点关联多个交接 Watcher。请在全局监视器中按各自身份编辑。")
            return
        if watcher_mode:
            spec = self.graph.registry.get(self.graph.nodes[node_id].spec)
            if not gate or not spec.runtime or spec.runtime.op not in GLOBAL_WATCHER_HANDOFF_OPS:
                self.status.setText("监听触发需要经典模板或颜色 Watcher 节点，以及已绑定在途身份的让出节点。")
                return
        try:
            self._load_context_fields()
            _, condition = self._group("触发与默认行为")
            self.entry = self._link(
                condition, "释放后 → 子蓝图入口" if gate else "命中 → 子蓝图入口",
                (gate, "released") if gate else matched, self.graph.child_inputs[child_id], required=True,
            )
            if watcher_mode:
                self._link(condition, "监听结束或未启用 → 出口", (gate, "skipped"))
                self._watcher_fields(condition, node_id, gate)
            else:
                self._link(condition, "未命中 → 默认行为", missed)
            self._parameters(condition, node_id, _CONDITION_PARAMS, self.parameter_edits)
            _, exits = self._group("子蓝图出口")
            self.summary = {}
            for source, label in self.graph.child_outputs[child_id].items():
                combo = self._link(exits, label, source)
                combo.currentIndexChanged.connect(self._load_checks)
                self.summary[source] = combo
            self.check_area = QWidget()
            self.checks = QVBoxLayout(self.check_area)
            self.checks.setContentsMargins(0, 0, 0, 0)
            self.details.addWidget(self.check_area)
            self._load_checks()
        except ValueError as error:
            self.status.setText(str(error))

    def _watcher_fields(self, form, node_id, gate):
        self.watcher = self.saved_watcher or BlueprintV2Watcher(
            id=f"watcher_{uuid4().hex}", name=self.graph.labels[node_id], watch_node=node_id,
            action=GLOBAL_WATCHER_HANDOFF_ACTION, target_node=gate,
        )
        self.watch_enabled = QCheckBox("启用监听并随 Run 启动")
        self.watch_enabled.setChecked(self.watcher.enabled)
        form.addRow(self.watch_enabled)
        self.watch_rearm = QCheckBox("目标消失后重新武装")
        self.watch_rearm.setChecked(bool(getattr(self.watcher, "rearm_on_disappear", True)))
        form.addRow(self.watch_rearm)
        self.watch_scope = QLineEdit(self.watcher.scope)
        form.addRow("阶段作用域或 global", self.watch_scope)
        self.watch_numbers = {}
        for name, label, minimum, maximum in (
            ("priority", "优先级", 0, 100),
            ("interval_ms", "采样间隔 ms", 50, 3_600_000),
            ("stable_hits", "连续新帧命中次数", 1, 10_000),
            ("cooldown_ms", "冷却 ms", 0, 86_400_000),
            ("max_event_age_ms", "证据最大年龄 ms", 1, 86_400_000),
        ):
            spin = QSpinBox()
            spin.setRange(minimum, maximum)
            spin.setValue(getattr(self.watcher, name))
            self.watch_numbers[name] = spin
            form.addRow(label, spin)
        form.addRow(QLabel("能力调用的「已派发」进入监听等待。检测到消失后重新武装。"))

    def _default_invoke(self, gate):
        links = [
            edge for edge in self.graph.project.edges
            if edge.enabled and edge.kind == "data" and edge.dst_node == gate and edge.dst_port == "default_dispatch"
        ]
        if len(links) != 1:
            raise ValueError("请将一个正式能力调用的「在途任务身份」连接至该让出节点。")
        return links[0].src_node

    def _load_context_fields(self):
        _, form = self._group("目标与阶段节点")
        for specs, names, label in (
            ({"task.goal"}, ("goal_name",), "任务目标"),
            ({"state.set"}, ("state_id", "scope"), "设置阶段"),
            ({"state.transition"}, ("from_state", "to_state", "scope"), "切换阶段"),
        ):
            nodes = [node for node in self.graph.nodes.values() if node.spec in specs]
            for node in nodes:
                if len(nodes) > 1:
                    form.addRow(QLabel(f"{label} · {node.title or node.id} [{node.id}]"))
                self._parameters(form, node.id, names, self.parameter_edits)
        if form.rowCount() == 0:
            form.addRow(QLabel("可从画布添加任务目标、设置状态及状态切换节点。"))

    def _parameters(self, form, node_id, names, edits, draft=None):
        node = self.graph.nodes[node_id]
        spec = self.graph.registry.get(node.spec)
        for param in spec.params:
            if param.name not in names:
                continue
            value = node.params.get(param.name, param.default)
            if param.param_type == "bool":
                widget = QCheckBox()
                read, write = widget.isChecked, widget.setChecked
            elif param.param_type == "choice":
                widget = QComboBox()
                widget.addItems(param.choices)
                read, write = widget.currentText, widget.setCurrentText
            elif param.param_type in {"int", "float"}:
                widget = QSpinBox() if param.param_type == "int" else QDoubleSpinBox()
                if param.param_type == "float":
                    widget.setDecimals(6)
                widget.setRange(
                    param.min_value if param.min_value is not None else 0,
                    param.max_value if param.max_value is not None else 2_147_483_647,
                )
                read, write = widget.value, widget.setValue
            else:
                widget = QLineEdit()
                read, write = widget.text, widget.setText
            write(value)
            initial = read()
            if draft is not None and (node_id, param.name) in draft:
                write(draft[node_id, param.name])
            widget.setToolTip(param.description)
            form.addRow(param.label, widget)
            edits.append((node_id, param.name, read, initial))

    def _load_checks(self):
        edited_checks = {source: combo.currentData() for source, combo in self.check_links.items()}
        edited_params = {(node, name): read() for node, name, read, _ in self.check_parameter_edits}
        self._clear(self.checks)
        self.check_links = {}
        self.check_parameter_edits = []
        active_node = self.trigger.currentData()
        checks_by_id = {}
        for combo in self.summary.values():
            target = combo.currentData()
            if target and target[0] != active_node:
                condition = self.graph.conditions.get(target[0])
                if condition and target == condition[0]:
                    checks_by_id[target[0]] = condition
        try:
            for node_id, (_, success, failure) in checks_by_id.items():
                group = QGroupBox(f"完成判断 · {self.graph.labels[node_id]} [{node_id}]")
                form = QFormLayout(group)
                form.setRowWrapPolicy(QFormLayout.WrapLongRows)
                self.checks.addWidget(group)
                self._parameters(form, node_id, _CONDITION_PARAMS, self.check_parameter_edits, edited_params)
                for label, source in (("判断通过", success), ("判断未通过 → 失败出口", failure)):
                    saved_route = self.graph.route(source)
                    combo = self._choices(self.graph.inputs, edited_checks.get(source, saved_route))
                    form.addRow(label, combo)
                    self.check_links[source] = combo
        except ValueError as error:
            self.status.setText(str(error))
            self.apply_button.setEnabled(False)
            return
        self.status.setText("如需后置判断，将子蓝图完成出口指向已有条件节点。")
        self.apply_button.setEnabled(True)

    def _apply(self):
        child_id = self.child.currentData()
        if self.entry.currentData() not in self.graph.child_inputs[child_id]:
            self.status.setText("请选择所选子蓝图的正式执行入口。")
            return
        routes = {source: combo.currentData() for source, combo in (self.links | self.check_links).items()}
        gate = self.handoff.currentData()
        params = {}
        for node_id, name, read, initial in self.parameter_edits + self.check_parameter_edits:
            value = read()
            if value != initial:
                params.setdefault(node_id, {})[name] = value
        try:
            node_id = self.trigger.currentData()
            entry, matched, missed = self.graph.conditions[node_id]
            watch = None
            removed = ""
            if self.trigger_mode.currentData() == "watcher":
                invoke_port = (self._default_invoke(gate), "dispatched")
                anchor = self.graph.route(invoke_port)
                siblings = {row.target_node for row in self.graph.project.watchers
                            if row.action == GLOBAL_WATCHER_HANDOFF_ACTION}
                if not anchor or anchor[0] not in siblings:
                    routes[invoke_port] = (gate, "exec_in")
                params.setdefault(gate, {})["trigger_mode"] = "watcher"
                watch = replace(
                    self.watcher, enabled=self.watch_enabled.isChecked(), target_node=gate,
                    scope=self.watch_scope.text().strip(),
                    rearm_on_disappear=self.watch_rearm.isChecked(),
                    **{name: spin.value() for name, spin in self.watch_numbers.items()},
                )
            else:
                if self.saved_watcher:
                    old_gate = self.saved_watcher.target_node
                    invoke_port = (self._default_invoke(old_gate), "dispatched")
                    if self.graph.route(invoke_port) == (old_gate, "exec_in"):
                        routes[invoke_port] = entry
                    removed = self.saved_watcher.id
                if gate:
                    routes[matched] = (gate, "exec_in")
                    routes[gate, "skipped"] = routes[missed]
                    params.setdefault(gate, {})["trigger_mode"] = "flow"
            self.candidate = self.graph.candidate(routes, params, watcher=watch, removed_watcher_id=removed)
        except ValueError as error:
            self.status.setText(f"标准编译未通过：{error}")
            return
        self.accept()
