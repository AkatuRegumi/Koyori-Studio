"""Author the supported Task Flow and Watcher patterns as ordinary Blueprint nodes."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Watcher
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation, plan_canonical_parent_instance_creation,
)
from automation_studio.capture_source_registry import CaptureSourceResource
from automation_studio.conditional_task_authoring import ConditionalTaskAuthoring
from automation_studio.global_watcher_contract import GLOBAL_WATCHER_SCHEDULER_SETTING
from automation_studio.global_watcher_scheduler import GLOBAL_WATCHER_HANDOFF_ACTION, GLOBAL_WATCHER_HANDOFF_OPS
from automation_studio.nodes.task_flow import (
    DEFAULT_BEHAVIOR_EXECUTION_MODES, DEFAULT_HANDOFF_SPEC, DEFAULT_RETURN_SPEC,
    TASK_CAPABILITY_INVOCATION_SPEC_ID, TASK_GOAL_SPEC_ID, TASK_MODULE_REFERENCE_SPEC_ID,
    TIMED_DIRECTIONAL_ACTION_MODES, TIMED_DIRECTIONAL_BEHAVIOR,
    TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS, TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS,
)
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.subblueprint_authoring import validate_saved_definition_assets


DEFAULT_RESOURCES = {
    "game_control_profile": "游戏控制配置",
    "supervised_desktop_io_policy": "监督式桌面 I/O 策略",
    "output_transport": "输出传输",
}


class TaskWorkspaceAuthoring(ConditionalTaskAuthoring):
    """Project editable routes and apply changes to a copy of the Blueprint."""

    def __init__(self, project, registry, source_path):
        super().__init__(project, registry, source_path)
        self.bindings = {}
        for edge in project.edges:
            if edge.enabled and edge.kind in {"data", "resource"}:
                self.bindings.setdefault((edge.dst_node, edge.dst_port), []).append(edge)
        self.defaults = {}
        for node in self.nodes.values():
            if node.spec != TASK_CAPABILITY_INVOCATION_SPEC_ID or not node.params.get("execute"):
                continue
            goal = self._provider(node.id, "active_goal", TASK_GOAL_SPEC_ID, "active_goal")
            module = self._provider(node.id, "executor_bindings", TASK_MODULE_REFERENCE_SPEC_ID, "module_reference")
            if (goal and module and module.params.get("behavior") == TIMED_DIRECTIONAL_BEHAVIOR
                    and self._single_route((goal.id, "success")) == (module.id, "exec_in")
                    and self._single_route((module.id, "success")) == (node.id, "exec_in")):
                self.defaults[goal.id] = node.id
        self.phases = {node.id: node for node in self.nodes.values()
                       if node.spec in {"state.set", "state.transition"}}
        self.observers = {node_id: self.labels[node_id] for node_id in self.conditions
                          if self.registry.get(self.nodes[node_id].spec).runtime.op in GLOBAL_WATCHER_HANDOFF_OPS}

    def _provider(self, node_id, port, spec, output):
        edges = self.bindings.get((node_id, port), ())
        if len(edges) == 1 and edges[0].src_port == output:
            node = self.nodes.get(edges[0].src_node)
            if node and node.spec == spec:
                return node
        return None

    def _single_route(self, source):
        return self.route(source) if len(self.routes.get(source, ())) <= 1 else None

    def phase_entry(self, phase_id):
        route = self._single_route((phase_id, "success"))
        return route[0] if route and route[1] == "exec_in" and route[0] in self.defaults else ""

    def goal(self):
        entry = self.nodes.get(self.project.entry_node)
        if entry and entry.spec == TASK_GOAL_SPEC_ID:
            return entry
        if entry and entry.spec in {"core.start", "state.set"}:
            route = self._single_route((entry.id, "success"))
            if route and route[0] in self.phases:
                route = self._single_route((route[0], "success"))
            node = self.nodes.get(route[0]) if route else None
            if node and node.spec == TASK_GOAL_SPEC_ID:
                return node
        return None

    def _compile(self, candidate):
        compile_blueprint_v2_to_runtime_plan(candidate, self.registry, source_path=self.source_path)
        return candidate

    @staticmethod
    def _position(project, x, y):
        occupied = [item.position for item in (*project.nodes, *project.subblueprint_instances)]
        while any(abs(pos.x - x) < 250 and abs(pos.y - y) < 220 for pos in occupied):
            y += 240
        return Position(x, y)

    def _node(self, project, spec, title, anchor, dx, dy, **params):
        position = self._position(project, anchor.position.x + dx, anchor.position.y + dy)
        node = BlueprintV2Node(f"node_{uuid4().hex}", spec, title, position, params=params)
        project.nodes.append(node)
        return node

    @staticmethod
    def _connect(project, source, target, kind="exec"):
        project.edges.append(BlueprintV2Edge(f"edge_{uuid4().hex}", kind, *source, *target))

    def set_goal(self, name):
        if not self.project.nodes and not self.project.entry_node and not self.project.subblueprint_instances:
            candidate = deepcopy(self.project)
            start = BlueprintV2Node(f"node_{uuid4().hex}", "core.start", "开始")
            candidate.nodes.append(start)
            candidate.entry_node = start.id
            main = self._node(candidate, TASK_GOAL_SPEC_ID, "主目标", start, 300, 0,
                              goal_name=name, intent_kind="custom")
            done = self._node(candidate, "core.log", "正常结束", main, 300, 240, message="任务结束")
            failed = self._node(candidate, "core.fail", "任务失败", main, 300, 480, reason="阶段或条件任务失败")
            self._connect(candidate, (start.id, "success"), (main.id, "exec_in"))
            self._connect(candidate, (main.id, "success"), (done.id, "exec_in"))
            self._connect(candidate, (main.id, "failure"), (failed.id, "exec_in"))
            return self._compile(candidate)
        goal = self.goal()
        if goal:
            return self.candidate({}, {goal.id: {"goal_name": name}})
        entry = self.nodes.get(self.project.entry_node)
        if not entry or entry.spec != "core.start":
            raise ValueError("当前入口无法无损映射为主目标。请从节点图设置正式目标。")
        route = self.route((entry.id, "success"))
        candidate = deepcopy(self.project)
        node = self._node(candidate, TASK_GOAL_SPEC_ID, "主目标", entry, 260, -210,
                          goal_name=name, intent_kind="custom")
        if route:
            existing_id = self.routes[entry.id, "success"][0].id
            existing = next(edge for edge in candidate.edges if edge.id == existing_id)
            existing.src_node = node.id
        self._connect(candidate, (entry.id, "success"), (node.id, "exec_in"))
        return self._compile(candidate)

    def resources_for(self, kind):
        return {resource.id: resource.name or resource.id for resource in self.project.resources
                if resource.resource_type == kind}

    def _resource_output(self, project, kind, resource_id, anchor):
        resource = next((item for item in project.resources
                         if item.id == resource_id and item.resource_type == kind), None)
        label = DEFAULT_RESOURCES.get(kind, kind)
        if resource is None:
            raise ValueError(f"缺少已选的 {label}。请在资源面板添加或选择已有资源。")
        spec_id = f"resource.{kind}"
        if not self.registry.has(spec_id):
            raise ValueError(f"资源 {kind} 需要在节点图明确绑定。")
        spec = self.registry.get(spec_id)
        port = next((port.name for port in spec.outputs if port.layer == "resource" and port.port_type == kind), None)
        if port is None:
            raise ValueError(f"资源 {kind} 需要在节点图明确绑定。")
        node = next((item for item in project.nodes if item.enabled and item.spec == spec_id
                     and item.params.get("resource_id") == resource.id), None)
        if node is None:
            node = self._node(project, spec_id, resource.name or spec.label, anchor, 0, 250, resource_id=resource.id)
        return node.id, port

    def _terminal(self, spec):
        # The blank initializer has explicit terminal edges on the declaration.
        goal = self.goal()
        if goal:
            port = "success" if spec == "core.log" else "failure"
            visited = set()
            node = goal
            while node and node.id not in visited:
                if node.spec == spec and not any(source[0] == node.id for source in self.routes):
                    return node.id, "exec_in"
                visited.add(node.id)
                out = "succeeded" if node.spec == TASK_CAPABILITY_INVOCATION_SPEC_ID and spec == "core.log" else port
                if node.spec in {"state.set", TASK_GOAL_SPEC_ID, TASK_MODULE_REFERENCE_SPEC_ID} and node.id != goal.id:
                    out = "success"
                route = self._single_route((node.id, out))
                node = self.nodes.get(route[0]) if route else None
            if spec == "core.fail":
                route = self._single_route((goal.id, "failure"))
                if route and route[0] in self.nodes and self.nodes[route[0]].spec == spec:
                    return route
        return None

    def create_phase(
        self,
        name,
        *,
        direction,
        hold_ms,
        resources,
        initial,
        action_mode="hold",
        tap_hold_ms=TIMED_DIRECTIONAL_DEFAULT_TAP_HOLD_MS,
        tap_gap_ms=TIMED_DIRECTIONAL_DEFAULT_TAP_GAP_MS,
        default_execution_mode="once",
    ):
        if action_mode not in TIMED_DIRECTIONAL_ACTION_MODES:
            raise ValueError(f"不支持的方向动作模式：{action_mode!r}。")
        if default_execution_mode not in DEFAULT_BEHAVIOR_EXECUTION_MODES:
            raise ValueError(f"不支持的默认行为执行模式：{default_execution_mode!r}。")
        graph = self if self.project.entry_node else TaskWorkspaceAuthoring(
            self.set_goal("主目标"), self.registry, self.source_path)
        candidate = deepcopy(graph.project)
        main = graph.goal()
        finish = graph._terminal("core.log")
        failure = graph._terminal("core.fail")
        if main is None or finish is None or failure is None:
            raise ValueError("自动建立阶段需要带正常与失败出口的主目标。已有复杂路线可选择已接好的定时方向行为。")
        goal = self._node(candidate, TASK_GOAL_SPEC_ID, f"{name} · 派发目标", main, 620, 0,
                          goal_name=f"{name} · 定时方向", intent_kind="custom")
        module_params = dict(
            intent_kind="custom", module_id="movement", module_kind="movement",
            behavior=TIMED_DIRECTIONAL_BEHAVIOR, direction=direction, hold_ms=hold_ms,
            action_mode=action_mode, dry_run_only=True,
        )
        if action_mode == "double_tap_hold":
            module_params["tap_hold_ms"] = int(tap_hold_ms)
            module_params["tap_gap_ms"] = int(tap_gap_ms)
        module = self._node(candidate, TASK_MODULE_REFERENCE_SPEC_ID, f"{name} · 定时方向", goal, 300, 0,
                            **module_params)
        invoke = self._node(candidate, TASK_CAPABILITY_INVOCATION_SPEC_ID, f"{name} · 执行默认行为", module, 300, 0,
                            execute=True, allow_real_input=False, default_execution_mode=default_execution_mode)
        self._connect(candidate, (goal.id, "success"), (module.id, "exec_in"))
        self._connect(candidate, (module.id, "success"), (invoke.id, "exec_in"))
        self._connect(candidate, (goal.id, "active_goal"), (invoke.id, "active_goal"), "data")
        self._connect(candidate, (module.id, "module_reference"), (invoke.id, "executor_bindings"), "resource")
        self._connect(candidate, (invoke.id, "succeeded"), finish)
        self._connect(candidate, (invoke.id, "failure"), failure)
        for kind in DEFAULT_RESOURCES:
            source = self._resource_output(candidate, kind, resources.get(kind), invoke)
            self._connect(candidate, source, (invoke.id, kind), "resource")
        return TaskWorkspaceAuthoring(candidate, self.registry, self.source_path).set_phase(
            name, goal.id, initial=initial)

    def set_phase(self, name, default_entry, *, phase_id="", initial=False, default_execution_mode=None):
        if default_entry not in self.defaults:
            raise ValueError("请选择一个完整的定时方向能力调用。")
        if default_execution_mode is not None and default_execution_mode not in DEFAULT_BEHAVIOR_EXECUTION_MODES:
            raise ValueError(f"不支持的默认行为执行模式：{default_execution_mode!r}。")
        if any(other != phase_id and self.phase_entry(other) == default_entry for other in self.phases):
            raise ValueError("每个阶段需要独立的默认行为实例。")
        candidate = deepcopy(self.project)
        if default_execution_mode is not None:
            invoke_id = self.defaults[default_entry]
            invoke_node = next(node for node in candidate.nodes if node.id == invoke_id)
            invoke_node.params["default_execution_mode"] = default_execution_mode
        if phase_id:
            phase = self.phases[phase_id]
            current = self.phase_entry(phase_id)
            if not current or (current != default_entry and self.watched_tasks(phase_id)):
                raise ValueError("当前阶段有交接或其他流程，请在节点图中修改默认行为。")
            node = next(node for node in candidate.nodes if node.id == phase_id)
            node.title = name
            if current != default_entry:
                edge_id = self.routes[phase_id, "success"][0].id
                next(edge for edge in candidate.edges if edge.id == edge_id).dst_node = default_entry
        else:
            scope = f"phase_{uuid4().hex}"
            node = self._node(candidate, "state.set", name, self.nodes[default_entry], -260, -180,
                              state_id=scope, scope=scope)
            if initial:
                entry = self.project.entry_node
                main = self.goal()
                finish = self._terminal("core.log") if main and main.id not in self.defaults else None
                if entry == default_entry:
                    candidate.entry_node = node.id
                elif self.route((entry, "success")) == (default_entry, "exec_in"):
                    edge_id = self.routes[entry, "success"][0].id
                    next(edge for edge in candidate.edges if edge.id == edge_id).dst_node = node.id
                elif finish and self.route((main.id, "success")) == finish:
                    edge_id = self.routes[main.id, "success"][0].id
                    next(edge for edge in candidate.edges if edge.id == edge_id).dst_node = node.id
                else:
                    raise ValueError("选定行为不是当前入口的直接下一步。请在节点图设置起始阶段。")
            self._connect(candidate, (node.id, "success"), (default_entry, "exec_in"))
        return self._compile(candidate), node.id

    def prepare_observer(self, project, phase_id, *, name, capture_id, pattern_kind, pattern_id, region_id):
        if pattern_kind not in {"template_image", "color_point_set"}:
            raise ValueError("请选择已有模板图或颜色点集。")
        capture = next((item for item in project.resources if item.id == capture_id
                        and item.resource_type == "capture_source"), None)
        if capture is None:
            raise ValueError("缺少已选截图源。请在资源面板添加或选择正式 CaptureSource。")
        space = CaptureSourceResource.from_blueprint_resource(capture).coordinate_space
        pattern_port = "template" if pattern_kind == "template_image" else "color_points"
        spec = "watcher.template_match" if pattern_kind == "template_image" else "watcher.color_match"
        pattern = next((item for item in project.resources if item.id == pattern_id
                        and item.resource_type == pattern_kind), None)
        if pattern is None:
            raise ValueError("缺少已选模板或颜色点集。请在资源面板选择已有资源。")
        if pattern_kind == "color_point_set":
            if not any(point.get("enabled", True) for point in pattern.value.get("points", ())):
                raise ValueError("颜色点集没有可用采样点，请在资源面板配置。")
            if pattern.value.get("coordinate_space", pattern.value.get("space", "screen")) != space:
                raise ValueError("颜色点集与截图源的坐标空间不同，请在资源面板选择对应资源。")
        else:
            path = str(pattern.value.get("path") or "").strip()
            if not path or not (Path(self.source_path).parent / path).is_file():
                raise ValueError("模板图文件不存在，请在资源面板修复模板路径。")
        node = self._node(project, spec, f"{name} · 观察", self.phases[phase_id], 0, 480,
                          coordinate_space=space, mock_hit=False)
        inputs = [("capture_source", capture_id, "capture_source"), (pattern_kind, pattern_id, pattern_port)]
        if region_id:
            inputs.append(("region", region_id, "region"))
        for kind, resource_id, port in inputs:
            self._connect(project, self._resource_output(project, kind, resource_id, node), (node.id, port), "resource")
        return node.id

    def prepare_child(self, project, phase_id, path):
        anchor = self.phases[phase_id]
        try:
            validate_saved_definition_assets(path)
            plan = plan_canonical_parent_instance_creation(project, parent_path=self.source_path,
                child_path=Path(path), registry=self.registry,
                position=self._position(project, anchor.position.x + 600, anchor.position.y + 480))
        except (OSError, ValueError) as error:
            raise ValueError(f"无法使用子蓝图。请选择具有正式接口的已保存子蓝图：{error}") from error
        instance = apply_canonical_parent_instance_creation(project, plan)
        ports = instance.pinned_interface_snapshot.ports
        if not all(any(port.edge_kind == "exec" and port.direction == direction for port in ports)
                   for direction in ("input", "output")):
            raise ValueError("子蓝图需要正式执行入口和出口。请在子蓝图的接口编辑器中配置。")
        for port in ports:
            if port.direction != "input" or port.edge_kind == "exec":
                continue
            if port.edge_kind == "data" and port.required and port.default is None:
                raise ValueError(f"子蓝图需要数据输入「{port.display_name}」。请先用节点图提供该输入。")
            if port.edge_kind != "resource":
                continue
            matches = [item for item in project.resources if item.resource_type == port.port_type]
            if len(matches) > 1:
                raise ValueError(f"子蓝图资源「{port.display_name}」有多个父级匹配项。请在节点图明确绑定。")
            if not matches and port.required and port.default is None:
                raise ValueError(f"缺少子蓝图资源「{port.display_name}」({port.port_type})，请先在资源面板添加。")
            if matches:
                source = self._resource_output(project, port.port_type, matches[0].id, instance)
                self._connect(project, source, (instance.instance_id, port.interface_port_id), "resource")
        return instance.instance_id

    def watched_tasks(self, phase_id):
        phase = self.phases.get(phase_id)
        scope = phase.params.get("scope") if phase else None
        invoke = self.defaults.get(self.phase_entry(phase_id))
        rows = []
        for watcher in self.project.watchers:
            if watcher.action != GLOBAL_WATCHER_HANDOFF_ACTION:
                continue
            edges = self.bindings.get((watcher.target_node, "default_dispatch"), ())
            owns = len(edges) == 1 and edges[0].src_node == invoke
            if not phase_id or (owns and watcher.scope in {scope, "global"}):
                route = self._single_route((watcher.target_node, "released"))
                instance = route[0] if route and route in self.child_inputs.get(route[0], {}) else ""
                rows.append((watcher, instance))
        return rows

    def available_children(self):
        connected = {node for edge in self.project.edges if edge.enabled and edge.kind == "exec"
                     for node in (edge.src_node, edge.dst_node)}
        return {instance: self.labels[instance] for instance in self.child_inputs if instance not in connected}

    def flow_tasks(self):
        watched = {row.watch_node for row in self.project.watchers if row.action == GLOBAL_WATCHER_HANDOFF_ACTION}
        for node_id, (_, matched, _) in self.conditions.items():
            if node_id in watched:
                continue
            route = self._single_route(matched)
            if route and route[0] in self.nodes and self.nodes[route[0]].spec == DEFAULT_HANDOFF_SPEC:
                route = self._single_route((route[0], "released"))
            if route and route in self.child_inputs.get(route[0], {}):
                yield node_id, route[0]

    def add_watched_task(self, phase_id, *, name, observer, child_entry, success_exit, check,
                         exit_target, next_phase, interval_ms, stable_hits, cooldown_ms, priority,
                         idle_exit_target=None, rearm_on_disappear=True):
        phase = self.phases[phase_id]
        default_entry = self.phase_entry(phase_id)
        invoke = self.defaults.get(default_entry)
        scope = phase.params.get("scope")
        if not invoke or not scope or scope == "global":
            raise ValueError("请选择显式作用域和定时方向默认行为都已确定的阶段。")
        if observer not in self.observers or any(row.watch_node == observer for row in self.project.watchers):
            raise ValueError("请选择尚未绑定 Watcher 的正式模板或颜色观察节点。")
        child = child_entry[0]
        if (child not in self.available_children() or child_entry not in self.child_inputs[child]
                or success_exit not in self.child_outputs[child]
                or self.child_outcomes.get(success_exit) in {"failure", "cancelled"}):
            raise ValueError("请选择未接线子蓝图的正式入口与成功出口。")
        if exit_target not in self.inputs or exit_target[0] in {invoke, default_entry, child, phase_id, observer, check}:
            raise ValueError("请选择独立的失败或监听结束出口。")
        if next_phase:
            if next_phase == phase_id or not self.phase_entry(next_phase):
                raise ValueError("请选择已绑定另一默认行为的目标阶段。")
            target = self.phases[next_phase]
            current_state = phase.params.get("state_id" if phase.spec == "state.set" else "to_state")
            if target.spec == "state.transition" and target.params.get("from_state") not in {None, "", current_state}:
                raise ValueError("目标阶段的状态切换要求从另一阶段进入。")
        if check:
            check_entry, yes, no = self.conditions[check]
            if (self.route(yes) or self.route(no)
                    or any(edge.enabled and edge.kind == "exec" and edge.dst_node == check for edge in self.project.edges)):
                raise ValueError("请选择未接线的完成判断，避免改变其他流程。")
        anchor = self.route((invoke, "dispatched"))
        sibling_gates = {watcher.target_node for watcher, _ in self.watched_tasks(phase_id)}
        if anchor and (anchor[1] != "exec_in" or anchor[0] not in sibling_gates):
            raise ValueError("默认行为的已派发出口属于其他流程。请在节点图中处理该路线。")

        candidate = deepcopy(self.project)
        invoke_node = next(node for node in candidate.nodes if node.id == invoke)
        invoke_node.params["runner_managed_inflight"] = True
        observer_node = self.nodes[observer]
        gate = self._node(candidate, DEFAULT_HANDOFF_SPEC, f"{name} · 安全交接", observer_node, 300, 0,
                          trigger_mode="watcher")
        good = self._node(candidate, DEFAULT_RETURN_SPEC, f"{name} · 完成返回", gate, 560, 0,
                          resume_default=not next_phase)
        self._connect(candidate, (invoke, "inflight_task"), (gate.id, "default_dispatch"), "data")
        self._connect(candidate, (gate.id, "handoff"), (good.id, "handoff"), "data")
        if not anchor:
            self._connect(candidate, (invoke, "dispatched"), (gate.id, "exec_in"))
        self._connect(candidate, (gate.id, "skipped"), idle_exit_target or exit_target)
        self._connect(candidate, (gate.id, "released"), child_entry)
        if next_phase:
            self._connect(candidate, (good.id, "finished"), (next_phase, "exec_in"))
        else:
            self._connect(candidate, (good.id, "resume"), (invoke, "exec_in"))
            self._connect(candidate, (good.id, "finished"), exit_target)
        other_exits = [port for port in self.child_outputs[child] if port != success_exit]
        if check or other_exits:
            bad = self._node(candidate, DEFAULT_RETURN_SPEC, f"{name} · 失败返回", gate, 560, 230,
                             resume_default=False)
            self._connect(candidate, (gate.id, "handoff"), (bad.id, "handoff"), "data")
            self._connect(candidate, (bad.id, "finished"), exit_target)
            for port in other_exits:
                self._connect(candidate, port, (bad.id, "exec_in"))
            if check:
                self._connect(candidate, yes, (good.id, "exec_in"))
                self._connect(candidate, no, (bad.id, "exec_in"))
        self._connect(candidate, success_exit, check_entry if check else (good.id, "exec_in"))
        candidate.watchers.append(BlueprintV2Watcher(id=f"watcher_{uuid4().hex}", name=name,
            watch_node=observer, action=GLOBAL_WATCHER_HANDOFF_ACTION, target_node=gate.id,
            scope=scope, interval_ms=interval_ms, stable_hits=stable_hits, cooldown_ms=cooldown_ms,
            priority=priority, rearm_on_disappear=bool(rearm_on_disappear)))
        candidate.settings[GLOBAL_WATCHER_SCHEDULER_SETTING] = True
        return self._compile(candidate)
