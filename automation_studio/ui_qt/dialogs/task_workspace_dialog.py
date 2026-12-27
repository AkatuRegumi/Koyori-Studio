"""The high-level Blueprint authoring surface in Workbench."""

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSpinBox, QVBoxLayout,
)

from automation_studio.nodes.task_flow import (
    TASK_MODULE_REFERENCE_SPEC_ID, TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS,
    TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS,
)
from automation_studio.task_workspace_authoring import DEFAULT_RESOURCES, TaskWorkspaceAuthoring
from .conditional_task_dialog import ConditionalTaskDialog


def _choices(rows, *, empty=None):
    combo = QComboBox()
    if empty is not None:
        combo.addItem(empty, "")
    for value, label in rows.items():
        combo.addItem(label, value)
    return combo


def _plain_label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def _resource_choices(rows, *, optional=False):
    return _choices(rows, empty="使用整个截图区域" if optional else "请选择已有资源…" if len(rows) != 1 else None)


def _form_dialog(title, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(495)
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    form.setRowWrapPolicy(QFormLayout.WrapLongRows)
    layout.addLayout(form)
    status = _plain_label()
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("应用")
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog, form, status, buttons


def summarize_watcher_battle(graph, battle, watcher_id, instance_id):
    """Extract truthful battle-report metrics for one watched conditional task."""
    if not battle or not watcher_id:
        return None
    watcher = next((row for row in graph.project.watchers if row.id == watcher_id), None)
    if watcher is None:
        return None
    counts = battle.get("handoffs")
    returns = {
        edge.dst_node for edge in graph.project.edges
        if edge.enabled and edge.kind == "data" and edge.src_node == watcher.target_node
        and edge.src_port == "handoff" and edge.dst_port == "handoff"
    }
    timeline = battle.get("timeline", ())
    evidence = [row for row in timeline if row.get("watcher_id") == watcher_id]
    released = sum(
        row["event"] == "default_handoff_release" and row["release_confirmed"] is True
        for row in evidence
    )
    returned = [
        row for row in timeline
        if row["event"] == "default_handoff_return" and row["node_id"] in returns
    ]
    resumed = sum(row["outcome"] == "resume" for row in returned)
    effects = [
        row["effect_state"] for row in timeline
        if instance_id and row.get("instance_path") == instance_id and row.get("effect_state")
    ]
    effect = effects[-1].replace("REJECTED", "FAILED（因果拒绝）") if effects else ""
    accepted = counts.get(watcher_id, 0) if counts is not None else None
    return {
        "run_id": battle.get("run_id", ""),
        "accepted": accepted,
        "released": released,
        "returned": len(returned),
        "resumed": resumed,
        "effect": effect,
    }


def open_phase_form_dialog(graph, phase_id="", *, parent=None, on_prepare=None):
    """Open the canonical H3 phase create/edit form and return (project, selected_phase_id) or None."""
    dialog, form, status, buttons = _form_dialog("编辑阶段" if phase_id else "新建阶段", parent)
    phase = graph.phases.get(phase_id)
    name = QLineEdit((phase.title or phase.params.get("state_id") or phase.params.get("to_state") or "")
                     if phase else "")
    defaults = _choices({goal: graph.labels[invoke] for goal, invoke in graph.defaults.items()},
                        empty="选择定时方向行为…")
    if phase_id:
        defaults.setCurrentIndex(defaults.findData(graph.phase_entry(phase_id)))
    initial = QCheckBox("用作起始阶段")
    continuous_mode = QCheckBox("自然到期后连续执行 (continuous)")
    if phase_id:
        current_entry = graph.phase_entry(phase_id)
        invoke_id = graph.defaults.get(current_entry, "")
        if invoke_id and invoke_id in graph.nodes:
            continuous_mode.setChecked(graph.nodes[invoke_id].params.get("default_execution_mode") == "continuous")
    form.addRow("阶段名称", name)
    form.addRow("默认行为", defaults)
    form.addRow("执行模式", continuous_mode)
    choices = {}
    result = [None]

    def prepare(key):
        dialog.reject()
        if on_prepare is not None:
            on_prepare(key)

    if not phase_id:
        defaults.setItemText(0, "用已有资源创建定时方向")
        initial.setChecked(not graph.phases)
        form.addRow(initial)
        direction = QComboBox()
        params = graph.registry.get(TASK_MODULE_REFERENCE_SPEC_ID).params
        direction.addItems(next(param.choices for param in params if param.name == "direction"))
        action_mode = QComboBox()
        action_mode.addItem("普通长按 (hold)", "hold")
        action_mode.addItem("双击并长按 (double_tap_hold)", "double_tap_hold")
        hold = QSpinBox()
        duration = next(param for param in params if param.name == "hold_ms")
        hold.setRange(duration.min_value, duration.max_value)
        hold.setValue(duration.default)
        tap_hold = QSpinBox()
        tap_hold_spec = next(param for param in params if param.name == "tap_hold_ms")
        tap_hold.setRange(tap_hold_spec.min_value, tap_hold_spec.max_value)
        tap_hold.setValue(TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS)
        tap_gap = QSpinBox()
        tap_gap_spec = next(param for param in params if param.name == "tap_gap_ms")
        tap_gap.setRange(tap_gap_spec.min_value, tap_gap_spec.max_value)
        tap_gap.setValue(TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS)
        form.addRow("方向", direction)
        form.addRow("动作模式", action_mode)
        form.addRow("保持时间 ms", hold)
        form.addRow("首次点按 ms", tap_hold)
        form.addRow("双击间隔 ms", tap_gap)
        for kind, label in DEFAULT_RESOURCES.items():
            combo = _resource_choices(graph.resources_for(kind))
            choices[kind] = combo
            form.addRow(label, combo)
        resources_button = QPushButton("打开资源面板", clicked=lambda: prepare("resources"))
        form.addRow(resources_button)

        def show_default_resources():
            create = not defaults.currentData()
            is_double_tap = create and action_mode.currentData() == "double_tap_hold"
            for widget in (direction, action_mode, hold, *choices.values(), resources_button):
                form.setRowVisible(widget, create)
            for widget in (tap_hold, tap_gap):
                form.setRowVisible(widget, is_double_tap)
            if not create:
                selected_invoke = graph.defaults.get(defaults.currentData(), "")
                if selected_invoke and selected_invoke in graph.nodes:
                    continuous_mode.setChecked(
                        graph.nodes[selected_invoke].params.get("default_execution_mode") == "continuous"
                    )
            missing = [DEFAULT_RESOURCES[k] for k in choices if not graph.resources_for(k)]
            status.setText("缺少 " + "、".join(missing) + "。请打开资源面板。" if create and missing else "")

        defaults.currentIndexChanged.connect(show_default_resources)
        action_mode.currentIndexChanged.connect(show_default_resources)
        show_default_resources()

    def apply():
        try:
            title = name.text().strip()
            if not title:
                raise ValueError("请输入阶段名称。")
            exec_mode = "continuous" if continuous_mode.isChecked() else "once"
            if not phase_id and not defaults.currentData():
                project, selected = graph.create_phase(
                    title,
                    direction=direction.currentText(),
                    hold_ms=hold.value(),
                    resources={key: combo.currentData() for key, combo in choices.items()},
                    initial=initial.isChecked(),
                    action_mode=action_mode.currentData(),
                    tap_hold_ms=tap_hold.value(),
                    tap_gap_ms=tap_gap.value(),
                    default_execution_mode=exec_mode,
                )
            else:
                project, selected = graph.set_phase(
                    title,
                    defaults.currentData(),
                    phase_id=phase_id,
                    initial=initial.isChecked(),
                    default_execution_mode=exec_mode,
                )
            result[0] = (project, selected)
        except ValueError as error:
            status.setText(str(error))
            return
        dialog.accept()

    buttons.accepted.connect(apply)
    dialog.exec()
    return result[0]


def open_add_task_form_dialog(graph, phase_id, *, parent=None, on_prepare=None):
    """Open the canonical H3 conditional-task form and return candidate BlueprintV2Project or None."""
    phase = phase_id
    dialog, form, status, buttons = _form_dialog("添加条件任务", parent)
    name = QLineEdit()
    used = {watcher.watch_node for watcher in graph.project.watchers}
    trigger = _choices({key: label for key, label in graph.observers.items() if key not in used})
    trigger.addItem("用已有资源新建观察", "")
    child = _choices(graph.available_children())
    file_button = QPushButton("选择已保存子蓝图文件…")
    imported = None
    preview = graph
    entry = QComboBox()
    success = QComboBox()
    other_exits = _plain_label()
    checks = _choices({key: graph.labels[key] for key in graph.conditions}, empty="子蓝图成功出口")
    exit_target = _choices({port: label.split(" [", 1)[0] for port, label in graph.inputs.items()
                            if port[0] in graph.nodes}, empty="选择出口…")
    target = _choices({key: value.title or value.params.get("state_id") or value.params.get("to_state")
                       for key, value in graph.phases.items() if key != phase and graph.phase_entry(key)},
                      empty="按原输入契约恢复默认行为")
    result = [None]

    def prepare(key):
        dialog.reject()
        if on_prepare is not None:
            on_prepare(key)

    def child_graph():
        return preview if child.currentData() == imported else graph

    def show_other_exits():
        labels = {"failure": "失败", "cancelled": "取消", "success": "其他通过出口"}
        others = []
        selected = child_graph()
        for port, label in selected.child_outputs.get(child.currentData(), {}).items():
            if port != success.currentData():
                kind = labels.get(selected.child_outcomes.get(port), "原始出口")
                others.append(f"{kind} · {label.split(' [', 1)[0]}")
        other_exits.setText("\n".join(others))
        other_exits.setVisible(bool(others))

    def load_ports():
        instance = child.currentData()
        selected = child_graph()
        for widget, ports in ((entry, selected.child_inputs), (success, selected.child_outputs)):
            widget.clear()
            options = ports.get(instance, {})
            if widget is success:
                options = {port: label for port, label in options.items()
                           if selected.child_outcomes.get(port) not in {"failure", "cancelled"}}
            if len(options) > 1:
                widget.addItem("请选择…", None)
            for port, label in options.items():
                prefix = "流程通过 · " if selected.child_outcomes.get(port) == "success" else ""
                widget.addItem(prefix + label.split(" [", 1)[0], port)
        show_other_exits()

    def choose_child():
        nonlocal imported, preview
        path, _ = QFileDialog.getOpenFileName(dialog, "选择正式子蓝图", str(Path(graph.source_path).parent),
                                              "Blueprint v2 (*.blueprint_v2.json *.json)")
        if not path:
            return
        candidate = deepcopy(graph.project)
        try:
            instance = graph.prepare_child(candidate, phase, path)
        except ValueError as error:
            status.setText(str(error))
            return
        selected = TaskWorkspaceAuthoring(candidate, graph.registry, graph.source_path)
        if instance not in selected.child_inputs:
            status.setText("所选文件的子蓝图接口无法解析。请在接口编辑器查看诊断。")
            return
        index = child.findData(imported) if imported is not None else -1
        if index >= 0:
            child.removeItem(index)
        imported, preview = instance, selected
        child.addItem(selected.labels[instance], instance)
        child.setCurrentIndex(child.count() - 1)
        status.clear()

    child.currentIndexChanged.connect(load_ports)
    file_button.clicked.connect(choose_child)
    success.currentIndexChanged.connect(show_other_exits)
    load_ports()
    form.addRow("任务名称", name)
    form.addRow("Watcher 观察来源", trigger)
    form.addRow("执行子蓝图", child)
    form.addRow("", file_button)
    form.addRow(QPushButton("创建子蓝图", clicked=lambda: prepare("create_child")))
    form.addRow("执行入口", entry)
    form.addRow("成功出口", success)
    form.addRow("后验判断", checks)
    form.addRow("通过后", target)
    form.addRow("失败、其他出口或监听结束", exit_target)
    form.addRow(other_exits)
    capture = _resource_choices(graph.resources_for("capture_source"))
    patterns = {(kind, identity): f"{label} · {name}" for kind, label in
                (("template_image", "模板"), ("color_point_set", "颜色"))
                for identity, name in graph.resources_for(kind).items()}
    pattern = _resource_choices(patterns)
    region = _resource_choices(graph.resources_for("region"), optional=True)
    form.addRow("截图源", capture)
    form.addRow("模板图或颜色点集", pattern)
    form.addRow("观察区域", region)
    resources_button = QPushButton("打开资源面板", clicked=lambda: prepare("resources"))
    form.addRow(resources_button)

    def show_observer_resources():
        for widget in (capture, pattern, region, resources_button):
            form.setRowVisible(widget, not trigger.currentData())

    trigger.currentIndexChanged.connect(show_observer_resources)
    show_observer_resources()
    invoke = graph.defaults[graph.phase_entry(phase)]
    failed = graph.route((invoke, "failure"))
    if failed:
        exit_target.setCurrentIndex(next((i for i in range(exit_target.count()) if exit_target.itemData(i) == failed), 0))
    numbers = {}
    for field, label, lo, hi, value in (
            ("interval_ms", "采样间隔 ms", 50, 3_600_000, 300),
            ("stable_hits", "连续新帧命中", 1, 10000, 1),
            ("cooldown_ms", "冷却 ms", 0, 86_400_000, 2000),
            ("priority", "同阶段优先级", 0, 100, 50)):
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setValue(value)
        numbers[field] = spin
        form.addRow(label, spin)
    rearm = QCheckBox("目标消失后重新武装")
    rearm.setChecked(True)
    form.addRow("重武装策略", rearm)
    if not child.count():
        status.setText("请选择具有正式接口的子蓝图文件，或从工作面打开子蓝图创建入口。")

    def apply():
        try:
            title = name.text().strip()
            if not title or not entry.currentData() or not success.currentData():
                raise ValueError("请输入任务名称并确认子蓝图入口与成功出口。")
            selected = child_graph()
            observer = trigger.currentData()
            if not observer:
                if not pattern.currentData():
                    raise ValueError("缺少模板图或颜色点集。请打开资源面板添加或选择正式资源。")
                candidate = deepcopy(selected.project)
                kind, identity = pattern.currentData()
                observer = selected.prepare_observer(candidate, phase, name=title, capture_id=capture.currentData(),
                    pattern_kind=kind, pattern_id=identity, region_id=region.currentData())
                selected = TaskWorkspaceAuthoring(candidate, graph.registry, graph.source_path)
            project = selected.add_watched_task(phase, name=title, observer=observer,
                child_entry=entry.currentData(), success_exit=success.currentData(), check=checks.currentData(),
                exit_target=exit_target.currentData(), next_phase=target.currentData(),
                idle_exit_target=graph.route((invoke, "succeeded")) if not trigger.currentData() or imported else None,
                rearm_on_disappear=rearm.isChecked(),
                **{key: spin.value() for key, spin in numbers.items()})
            result[0] = project
        except ValueError as error:
            status.setText(str(error))
            return
        dialog.accept()

    buttons.accepted.connect(apply)
    dialog.exec()
    return result[0]


class TaskWorkspaceDialog(QDialog):
    def __init__(self, graph, *, commit=None, battle_report=None, parent=None):
        super().__init__(parent)
        self.graph = graph
        self.commit = commit
        self.battle = battle_report or {}
        self.location = None
        self.setWindowTitle("高层任务")
        self.resize(735, 585)
        layout = QVBoxLayout(self)
        goal_row = QFormLayout()
        self.goal_name = QLineEdit()
        goal_row.addRow("主目标", self.goal_name)
        goal_button = QPushButton("应用主目标", clicked=self._set_goal)
        goal_row.addRow("", goal_button)
        layout.addLayout(goal_row)
        layout.addWidget(_plain_label("目标用于声明任务。阶段和条件任务沿蓝图的执行线运行。"))

        phase_row = QHBoxLayout()
        phase_row.addWidget(QLabel("阶段"))
        self.phase = QComboBox()
        self.phase.currentIndexChanged.connect(self._show_phase)
        phase_row.addWidget(self.phase, 1)
        phase_row.addWidget(QPushButton("新建阶段…", clicked=lambda: self._change_phase("")))
        self.edit_phase = QPushButton("编辑阶段…", clicked=lambda: self._change_phase(self.phase.currentData()))
        phase_row.addWidget(self.edit_phase)
        layout.addLayout(phase_row)
        self.phase_status = _plain_label()
        layout.addWidget(self.phase_status)

        self.tasks = QListWidget()
        self.tasks.currentItemChanged.connect(self._show_task)
        layout.addWidget(self.tasks, 1)
        self.task_status = _plain_label()
        layout.addWidget(self.task_status)
        row = QHBoxLayout()
        self.add_task = QPushButton("添加条件任务…", clicked=self._add_task)
        self.edit_task = QPushButton("编辑触发与验证…", clicked=self._edit_task)
        self.locate = QPushButton("定位节点", clicked=lambda: self._navigate(False))
        self.open_child = QPushButton("打开子蓝图", clicked=lambda: self._navigate(True))
        for button in (self.add_task, self.edit_task, self.locate, self.open_child):
            row.addWidget(button)
        layout.addLayout(row)
        preparation = QHBoxLayout()
        for label, action in (("打开资源面板", "resources"), ("创建子蓝图", "create_child"),
                              ("打开教学面板", "teaching")):
            preparation.addWidget(QPushButton(label, clicked=lambda checked=False, key=action: self._open_preparation(key)))
        preparation.addStretch()
        layout.addLayout(preparation)
        self.message = _plain_label()
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.accept)
        layout.addWidget(buttons)
        self._refresh()

    def _refresh(self, phase_id=""):
        goal = self.graph.goal()
        self.goal_name.setText(goal.params.get("goal_name", "") if goal else "")
        self.phase.blockSignals(True)
        self.phase.clear()
        self.phase.addItem("全部条件任务", "")
        for node in self.graph.phases.values():
            param = "state_id" if node.spec == "state.set" else "to_state"
            self.phase.addItem(node.title or node.params.get(param) or self.graph.registry.get(node.spec).label, node.id)
        self.phase.setCurrentIndex(max(0, self.phase.findData(phase_id)))
        self.phase.blockSignals(False)
        self._show_phase()

    def _replace(self, project, phase_id=""):
        if project.to_dict() != self.graph.project.to_dict():
            current = self.commit(project) if self.commit else project
            self.graph = TaskWorkspaceAuthoring(current, self.graph.registry, self.graph.source_path)
            self.battle = {}
            self.message.setText("已应用到蓝图。Ctrl+S 保存，Ctrl+Z 撤销本次操作。")
        self._refresh(phase_id)

    def _open_preparation(self, key):
        self.location = (key, "")
        self.accept()

    def _prepare_from_form(self, dialog, key):
        dialog.reject()
        self._open_preparation(key)

    def _set_goal(self):
        name = self.goal_name.text().strip()
        if not name:
            self.message.setText("请输入主目标名称。")
            return
        try:
            self._replace(self.graph.set_goal(name), self.phase.currentData())
        except ValueError as error:
            self.message.setText(str(error))

    def _show_phase(self):
        phase = self.phase.currentData()
        entry = self.graph.phase_entry(phase)
        self.edit_phase.setEnabled(bool(entry))
        scope = self.graph.phases[phase].params.get("scope") if entry else ""
        self.add_task.setEnabled(bool(entry and scope and scope != "global"))
        rows = self.graph.watched_tasks(phase)
        if entry:
            default = self.graph.labels[self.graph.defaults[entry]]
            switches = sum(row["event"] == "state_transition" and row["node_id"] == phase
                           for row in self.battle.get("timeline", ()))
            info = f"默认行为 · {default}"
            if not scope or scope == "global":
                info += " · 新增监听任务需要显式阶段作用域，请在节点图中设置。"
            if self.battle and switches:
                info += f" · 战报可追溯切入 {switches} 次"
        elif phase:
            info = "该阶段没有可直接映射的定时方向行为。可定位并编辑原图。"
        else:
            info = "首版自动交接支持已连接的定时方向行为。观察节点可复用，行为可用现有「插入已有蓝图」或封装功能准备。"
        self.phase_status.setText(info)
        self.tasks.clear()
        for watcher, instance in rows:
            label = f"{watcher.name}  ·  {self.graph.labels.get(instance, '转到画布查看流程')}"
            if not watcher.enabled:
                label += "  ·  已停用"
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, (watcher.id, instance, watcher.watch_node))
            self.tasks.addItem(item)
        if not phase:
            for node_id, instance in self.graph.flow_tasks():
                item = QListWidgetItem(f"{self.graph.labels[node_id]}  ·  {self.graph.labels[instance]}  ·  到达时判断")
                item.setData(Qt.UserRole, (None, instance, node_id))
                self.tasks.addItem(item)
        if self.tasks.count():
            self.tasks.setCurrentRow(0)
        self._show_task()

    def _show_task(self):
        identity = self.tasks.currentItem()
        self.edit_task.setEnabled(identity is not None)
        child = identity and identity.data(Qt.UserRole)[1]
        self.open_child.setEnabled(bool(child))
        self.locate.setEnabled(bool(identity or self.phase.currentData() or self.graph.goal()))
        self.task_status.clear()
        if identity and self.battle and identity.data(Qt.UserRole)[0]:
            watcher_id, instance_id, _ = identity.data(Qt.UserRole)
            metrics = summarize_watcher_battle(self.graph, self.battle, watcher_id, instance_id)
            if metrics:
                accepted = metrics["accepted"]
                status = f"Run {metrics['run_id']} · 已接纳交接 {accepted if accepted is not None else '未记录'}"
                if metrics["released"]:
                    status += f" · 时间线内确认释放 {metrics['released']} 次"
                if metrics["returned"]:
                    status += f" · 确认返回 {metrics['returned']} 次，其中获准恢复 {metrics['resumed']} 次"
                if metrics["effect"]:
                    status += f" · 最近可追溯效果 {metrics['effect']}"
                self.task_status.setText(status)

    def _navigate(self, child):
        item = self.tasks.currentItem()
        if child:
            self.location = ("child", item.data(Qt.UserRole)[1])
        elif item:
            self.location = ("node", item.data(Qt.UserRole)[2])
        else:
            self.location = ("node", self.phase.currentData() or self.graph.goal().id)
        self.accept()

    def _change_phase(self, phase_id):
        result = open_phase_form_dialog(
            self.graph,
            phase_id=phase_id,
            parent=self,
            on_prepare=self._open_preparation,
        )
        if result is not None:
            project, selected = result
            try:
                self._replace(project, selected)
            except ValueError as error:
                self.message.setText(str(error))

    def _add_task(self):
        phase = self.phase.currentData()
        project = open_add_task_form_dialog(
            self.graph,
            phase,
            parent=self,
            on_prepare=self._open_preparation,
        )
        if project is not None:
            try:
                self._replace(project, phase)
                self.tasks.setCurrentRow(self.tasks.count() - 1)
            except ValueError as error:
                self.message.setText(str(error))

    def _edit_task(self):
        _, _, node_id = self.tasks.currentItem().data(Qt.UserRole)
        dialog = ConditionalTaskDialog(self.graph, node_id, self)
        if dialog.exec() == QDialog.Accepted and dialog.candidate is not None:
            try:
                self._replace(dialog.candidate, self.phase.currentData())
            except ValueError as error:
                self.message.setText(str(error))
