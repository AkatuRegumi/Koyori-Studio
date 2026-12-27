"""Author a task outline directly into the existing Blueprint v2 graph."""

from collections import defaultdict
from copy import deepcopy
import json
import re

from jsonschema import Draft202012Validator

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Group, BlueprintV2Node
from automation_studio.blueprint_v2.models import Position
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.supervised_desktop_io import BROAD_DESKTOP_RUNTIME_OP_TO_ACTION
from automation_studio.weighted_action_pool import keyboard_key, parse_actions


OUTLINE_SCHEMA = "task_outline_v0_1"
FILL_SCHEMA = "task_outline_fill_v0_1"
TERMINALS = {"__done__": "正常结束", "__failed__": "运行失败", "__loop_entry__": "回到主循环"}
FILL_SPECS = (
    "core.wait", "vision.template_match", "vision.wait_template_match", "target.from_recognition",
    "input.click_target", "input.key_press", "input.weighted_action_pool", "logic.branch",
    "logic.compare", "timer.start", "timer.read", "timer.check", "variable.set", "variable.get",
    "variable.add", "controller.continuous_move_to_task",
)
_AUTO_PORTS = {"capture_source", "output_transport", "supervised_desktop_io_policy"}
_SCAFFOLD = "task_outline_scaffold"
_BODY = "task_outline_body"
_ROOT = "_task_outline"
_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"}
_TEXT = {"type": "string", "minLength": 1}


def _object(required, **properties):
    return {"type": "object", "required": required, "properties": properties, "additionalProperties": False}


_SOURCE = {"from": _ID, "from_port": _ID}
_FILL_VALIDATOR = Draft202012Validator(_object(
    ["schema", "stages"], schema={"const": FILL_SCHEMA},
    stages={"type": "object", "minProperties": 1, "propertyNames": _ID, "additionalProperties": _object(
        ["nodes", "entry_node", "edges", "exit_bindings"],
        entry_node=_ID,
        nodes={"type": "array", "minItems": 1, "items": _object(
            ["id", "spec"], id=_ID, spec=_TEXT, title={"type": "string"}, params={"type": "object"},
            resources={"type": "object", "additionalProperties": _TEXT},
        )},
        edges={"type": "array", "items": _object(
            ["from", "from_port", "to", "to_port"], **_SOURCE, to=_ID, to_port=_ID,
        )},
        exit_bindings={"type": "object", "propertyNames": _ID,
                       "additionalProperties": {"type": "array", "minItems": 1, "items": _object(
                           ["from", "from_port"], **_SOURCE,
                       )}},
    )},
))
_OUTLINE_VALIDATOR = Draft202012Validator(_object(
    ["schema", "entry_stage_id", "loop_mode", "stages"],
    schema={"const": OUTLINE_SCHEMA}, entry_stage_id=_ID, loop_mode={"enum": ["finite", "continuous"]},
    stages={"type": "array", "minItems": 1, "items": _object(
        ["stage_id", "order", "title", "goal", "hold_keys", "exits", "group_id", "position", "filled"],
        stage_id=_ID, order={"type": "integer", "minimum": 1}, title=_TEXT, goal=_TEXT, group_id=_ID,
        position=_object(["x", "y"], x={"type": "number"}, y={"type": "number"}),
        filled={"type": "boolean"}, hold_keys={"type": "array", "items": _TEXT, "uniqueItems": True},
        exits={"type": "object", "minProperties": 1, "propertyNames": _ID, "additionalProperties": _object(
            ["label", "target_stage_id"], label=_TEXT, target_stage_id=_TEXT,
        )},
    )},
))


def _validate(validator, payload):
    errors = list(validator.iter_errors(payload))
    if errors:
        raise ValueError("\n".join(f"{error.json_path}：{error.message}" for error in errors))


def can_start_outline(project):
    return not (any(not node.spec.startswith("resource.") for node in project.nodes)
                or project.edges or project.entry_node or project.watchers
                or project.subblueprint_instances or project.blueprint_interface)


def _stage_contract(outline):
    _validate(_OUTLINE_VALIDATOR, outline)
    stages = {s["stage_id"]: s for s in sorted(outline["stages"], key=lambda s: s["order"])}
    if len(stages) != len(outline["stages"]) or len({s["group_id"] for s in stages.values()}) != len(stages):
        raise ValueError("阶段 ID 与分组 ID 必须各自唯一。")
    if outline["entry_stage_id"] not in stages:
        raise ValueError("入口必须指向大纲中的阶段。")
    targets = set(stages) | {"__done__", "__failed__"}
    if outline["loop_mode"] == "continuous":
        targets.add("__loop_entry__")
    for stage in stages.values():
        if not stage["title"].strip() or not stage["goal"].strip():
            raise ValueError(f"{stage['stage_id']}：请填写阶段标题和目的。")
        keys = [keyboard_key(key) for key in stage["hold_keys"]]
        if len(set(keys)) != len(keys):
            raise ValueError(f"{stage['title']}：持续持键包含重复按键或别名。")
        stage["hold_keys"] = keys
        for name, exit_ in stage["exits"].items():
            if exit_["target_stage_id"] not in targets:
                raise ValueError(f"{stage['title']} · {name}：目标阶段无效，或有限大纲使用了主循环出口。")
    return stages


def _entry(stage_id):
    return f"{stage_id}__outline_entry"


def _body_entry(stage_id):
    return f"{stage_id}__outline_body"


def _exit(stage_id, name):
    return f"{stage_id}__outline_exit_{name}"


def _compile(project, registry, source_path):
    try:
        compile_blueprint_v2_to_runtime_plan(project, registry, source_path=source_path)
    except ValueError as exc:
        raise ValueError(f"Blueprint v2 编译未通过\n{exc}") from exc
    return project


def _editable_params(spec):
    return [p for p in spec.params if not p.name.startswith("mock_") and p.name != "concurrent_action"]


class _Assembly:
    def __init__(self, project, registry, *, scoped_stage=None):
        self.project = project
        self.registry = registry
        self.scoped_stage = scoped_stage
        self.resources = {item.id: item for item in project.resources}
        self.refs = defaultdict(list)
        for node in project.nodes:
            if node.enabled and node.spec.startswith("resource."):
                self.refs[(node.spec, node.params.get("resource_id"))].append(node)
        self.policy_actions = defaultdict(set)

    def link(self, src, port, dst, dst_port="exec_in", *, kind="exec", owner):
        self.project.edges.append(BlueprintV2Edge(
            f"{owner[0]}:{owner[1]}:{kind}:{src}:{port}:{dst}:{dst_port}", kind, src, port, dst, dst_port,
        ))

    def resource(self, node, port, resource_id, owner):
        resource = self.resources.get(resource_id)
        if resource is None or resource.resource_type != port.port_type:
            raise ValueError(f"{node.id}.{port.name}：资源 {resource_id!r} 不存在或不是 {port.port_type}。")
        spec_id = f"resource.{resource.resource_type}"
        if not self.registry.has(spec_id):
            raise ValueError(f"{node.id}.{port.name}：缺少正式资源引用节点 {spec_id}。")
        spec = self.registry.get(spec_id)
        output = next(p for p in spec.outputs if p.layer == "resource" and p.port_type == port.port_type)
        refs = self.refs[spec_id, resource_id]
        if len(refs) > 1:
            raise ValueError(f"资源 {resource_id} 有多个已启用的引用节点，请保留一个明确引用。")
        if not refs:
            prefix = f"{self.scoped_stage}__outline" if self.scoped_stage else _ROOT
            ref = BlueprintV2Node(f"{prefix}__ref_{resource_id}", spec_id, resource.name or resource.id,
                                  Position(-440, len(self.refs) * 180), params={"resource_id": resource_id},
                                  ui={_BODY: self.scoped_stage} if self.scoped_stage else {})
            self.project.nodes.append(ref)
            refs.append(ref)
        self.link(refs[0].id, output.name, node.id, port.name, kind="resource", owner=owner)
        return resource

    def bind(self, node, explicit, owner, hold_keys=()):
        spec = self.registry.get(node.spec)
        ports = {p.name: p for p in spec.inputs if p.layer == "resource" and p.authoring_connectable}
        unknown = set(explicit) - ports.keys()
        if unknown:
            raise ValueError(f"{node.id}：未知资源端口 {', '.join(sorted(unknown))}。")
        selected = {}
        for name, port in ports.items():
            if name in explicit:
                resource_id = explicit[name]
            elif port.required or name in _AUTO_PORTS:
                matches = [r.id for r in self.resources.values() if r.resource_type == port.port_type]
                if len(matches) != 1:
                    raise ValueError(f"{node.id}.{name}：请添加一个 {port.port_type} 资源，或明确选择现有 ID。"
                                     f"当前候选 {matches}。")
                resource_id = matches[0]
            else:
                continue
            selected[name] = self.resource(node, port, resource_id, owner)
        policy = selected.get("supervised_desktop_io_policy")
        if policy is not None:
            action = BROAD_DESKTOP_RUNTIME_OP_TO_ACTION.get(spec.runtime.op)
            if action:
                self.policy_actions[policy.id].add(action)
            elif node.spec == "controller.continuous_move_to_task":
                self.policy_actions[policy.id].update(("key_press", "key_down", "key_up"))
        if node.spec == "input.key_press":
            key = keyboard_key(node.params.get("key", "f4"))
            if key in hold_keys:
                raise ValueError(f"{node.id}：普通按键 {key} 会提前松开阶段托管键。")
        if hold_keys and node.spec == "input.weighted_action_pool":
            actions = parse_actions(selected["weighted_action_pool"].value)
            if any(a["enabled"] and a["weight"] > 0 and (a["key"] in hold_keys or a["semantic_action"])
                   for a in actions):
                raise ValueError(f"{node.id}：持键阶段请使用不包含托管键的直接按键技能池。")
        if hold_keys and node.spec == "controller.continuous_move_to_task":
            raise ValueError(f"{node.id}：持续移动会管理按键释放，请安排在独立的无持键阶段。")

    def update_policies(self):
        for resource_id, required in self.policy_actions.items():
            resource = self.resources[resource_id]
            current = resource.value.get("allowed_actions", [])
            if not isinstance(current, list) or any(not isinstance(action, str) for action in current):
                raise ValueError(f"{resource.id}.allowed_actions：请先在资源面板修正授权动作列表。")
            missing = required - set(current)
            if self.scoped_stage:
                if missing:
                    raise ValueError(f"{resource.id}：请先在资源面板批准 {', '.join(sorted(missing))}。")
            else:
                resource.value["allowed_actions"] = [*current, *sorted(missing)]

    def scaffold(self, outline, stages):
        sid = self.scoped_stage
        def replaces(ui):
            return _SCAFFOLD in ui and (sid is None or ui[_SCAFFOLD] == sid)

        self.project.nodes = [node for node in self.project.nodes if not replaces(node.ui)]
        edge_prefix = f"{_SCAFFOLD}:{sid}:" if sid is not None else f"{_SCAFFOLD}:"
        self.project.edges = [edge for edge in self.project.edges if not edge.id.startswith(edge_prefix)]
        previous_group = next((group for group in self.project.groups if sid and replaces(group.ui)), None)
        self.project.groups = [group for group in self.project.groups if not replaces(group.ui)]
        top = (_SCAFFOLD, _ROOT)
        start, gate, done, failed = (f"{_ROOT}__{s}" for s in ("start", "gate", "done", "failed"))

        def add(node_id, spec, title, x, y, stage_id=_ROOT, **params):
            node = BlueprintV2Node(node_id, spec, title, Position(x, y), params, ui={_SCAFFOLD: stage_id})
            self.project.nodes.append(node)
            return node

        if sid is None:
            add(start, "core.start", "大纲开始", 0, -300)
            add(done, "core.log", "正常结束", 500, -300, message="大纲正常结束")
            add(failed, "core.fail", "运行失败", 760, -300, reason="TASK_OUTLINE_FAILED")
            self.project.entry_node = start
            entry_id = _entry(outline["entry_stage_id"])
            self.project.settings["run_budget_mode"] = outline["loop_mode"]
            if outline["loop_mode"] == "continuous":
                add(gate, "orchestrator.bounded_cycle_gate", "主循环预算", 250, -300,
                    max_cycles=100_000, max_dispatches=100_000)
                self.link(start, "success", gate, owner=top)
                for port, target in (("continue", entry_id), ("completed", done), ("failure", failed)):
                    self.link(gate, port, target, owner=top)
            else:
                self.link(start, "success", entry_id, owner=top)
        targets = {"__done__": done, "__failed__": failed, "__loop_entry__": gate}

        for sid, stage in (stages.items() if sid is None else [(sid, stages[sid])]):
            owner = (_SCAFFOLD, sid)
            x, y = stage["position"]["x"], stage["position"]["y"]
            keys = stage["hold_keys"] if stage["filled"] else ()
            enter = _entry(sid)
            body = _body_entry(sid)
            add(enter, "core.log", stage["title"], x, y, sid, message=stage["title"])
            if stage["filled"]:
                add(body, "core.log", "进入内部实现", x + 260 * (len(keys) + 1), y, sid, message="")
            else:
                add(body, "core.fail", "待填充", x + 260, y, sid, reason=f"TASK_OUTLINE_STAGE_UNFILLED:{sid}")

            def key_chain(src, port, target, key_list, action, tag, row):
                for index, key in enumerate(key_list):
                    node_id = f"{sid}__outline_{tag}_{index}"
                    title = f"{'按下' if action == 'key_down' else '松开'} {key.upper()}"
                    self.bind(add(node_id, f"input.{action}", title, x + 260 * (index + 1), row, sid, key=key),
                              {}, owner)
                    self.link(src, port, node_id, owner=owner)
                    for failure_port in ("failure", "cancelled_before_issue"):
                        self.link(node_id, failure_port, failed, owner=owner)
                    src, port = node_id, "success"
                self.link(src, port, target, owner=owner)

            key_chain(enter, "success", body, keys, "key_down", "hold", y)
            for index, (name, exit_) in enumerate(stage["exits"].items()):
                anchor = _exit(sid, name)
                row = y + 200 + 145 * index
                add(anchor, "core.log", exit_["label"], x, row, sid, message=exit_["label"])
                target = exit_["target_stage_id"]
                key_chain(anchor, "success", targets.get(target, _entry(target)), reversed(keys),
                          "key_up", f"release_{name}", row)
            members = [node for node in self.project.nodes if node.ui.get(_SCAFFOLD) == sid or node.ui.get(_BODY) == sid]
            left = min(node.position.x for node in members) - 25
            top_y = min(node.position.y for node in members) - 55
            group = BlueprintV2Group(
                stage["group_id"], stage["title"], Position(left, top_y),
                width=max(node.position.x for node in members) - left + 250,
                height=max(node.position.y for node in members) - top_y + 140,
                node_ids=[node.id for node in members], ui={_SCAFFOLD: sid},
            )
            if previous_group is not None:
                remaining = {node.id for node in self.project.nodes} | {
                    instance.instance_id for instance in self.project.subblueprint_instances
                }
                group.node_ids = list(dict.fromkeys(
                    [node_id for node_id in previous_group.node_ids if node_id in remaining] + group.node_ids
                ))
                group.ui = previous_group.ui
                group.color, group.collapsed = previous_group.color, previous_group.collapsed
            self.project.groups.append(group)


def materialize_outline_scaffold(project, outline, registry, *, source_path=None):
    """Update a document's outline while preserving its filled stages."""
    old = project.meta.get("task_outline")
    if old is None and not can_start_outline(project):
        raise ValueError("请在空白或仅含资源的蓝图中创建大纲，现有节点图需要保留原入口。")
    outline = deepcopy(outline)
    stages = _stage_contract(outline)
    old_stages = {stage["stage_id"]: stage for stage in old["stages"]} if old else {}
    if old_stages.keys() - stages.keys():
        raise ValueError("此入口支持添加和编辑阶段，保留现有阶段与内部实现。")
    for sid, stage in stages.items():
        previous = old_stages.get(sid)
        stage["filled"] = bool(previous and previous["filled"])
        if stage["filled"] and (previous["hold_keys"] != stage["hold_keys"]
                                or previous["exits"].keys() != stage["exits"].keys()):
            raise ValueError(f"{stage['title']}：已填充阶段可编辑说明和出口去向，持键与出口 ID 属于内部实现契约。")
    candidate = deepcopy(project)
    assembly = _Assembly(candidate, registry)
    assembly.scaffold(outline, stages)
    assembly.update_policies()
    candidate.meta["task_outline"] = outline
    return _compile(candidate, registry, source_path)


def _fill_stage(assembly, stage, payload):
    sid = stage["stage_id"]
    owner = (_BODY, sid)
    x, y = stage["position"]["x"], stage["position"]["y"]
    ids = {}
    specs = {}
    for index, row in enumerate(payload["nodes"]):
        local = row["id"]
        spec_id = row["spec"]
        if local in ids or local.startswith("outline_"):
            raise ValueError(f"{sid}.{local}：节点 ID 重复或占用大纲保留命名。")
        if not assembly.registry.has(spec_id) or spec_id not in FILL_SPECS:
            raise ValueError(f"{sid}.{local}：不支持节点 spec {spec_id}，请使用提示词中的正式节点。")
        spec = assembly.registry.get(spec_id)
        params = row.get("params", {})
        unknown = set(params) - {p.name for p in _editable_params(spec)}
        if unknown:
            raise ValueError(f"{sid}.{local}：参数未开放或不存在 {', '.join(sorted(unknown))}。")
        node_id = f"{sid}__{local}"
        ids[local] = node_id
        specs[local] = spec
        line, col = divmod(index, 3)
        node = BlueprintV2Node(node_id, spec_id, row.get("title") or spec.label,
                               Position(x + 300 + col * 270, y + 240 + 145 * len(stage["exits"]) + line * 170),
                               deepcopy(params), ui={_BODY: sid})
        assembly.project.nodes.append(node)
        assembly.bind(node, row.get("resources", {}), owner, stage["hold_keys"])

    def port(local, name, *, output):
        spec = specs.get(local)
        ports = (spec.outputs if output else spec.inputs) if spec else ()
        match = next((p for p in ports if p.name == name and p.authoring_connectable), None)
        if match is None:
            raise ValueError(f"{sid}.{local}.{name}：没有这个{'输出' if output else '输入'}端口。")
        return match

    entry = payload["entry_node"]
    if port(entry, "exec_in", output=False).layer != "exec":
        raise ValueError(f"{sid}.{entry}：阶段入口需要 exec_in。")
    assembly.link(_body_entry(sid), "success", ids[entry], owner=owner)
    consumed = set()
    forwards = defaultdict(set)
    exit_sources = set()

    def wire(src, src_port, dst, dst_port, kind):
        if kind == "exec":
            if (src, src_port) in consumed:
                raise ValueError(f"{sid}.{src}.{src_port}：执行输出只允许一条去向。")
            consumed.add((src, src_port))
        assembly.link(ids[src], src_port, dst, dst_port, kind=kind, owner=owner)

    for edge in payload["edges"]:
        src, src_port, dst, dst_port = (edge[key] for key in ("from", "from_port", "to", "to_port"))
        layer = port(src, src_port, output=True).layer
        if layer not in {"exec", "data"} or port(dst, dst_port, output=False).layer != layer:
            raise ValueError(f"{sid}.{src}.{src_port} → {dst}.{dst_port}：只支持同层执行线或数据线。")
        wire(src, src_port, ids[dst], dst_port, layer)
        if layer == "exec":
            forwards[src].add(dst)

    bindings = payload["exit_bindings"]
    if bindings.keys() != stage["exits"].keys():
        raise ValueError(f"{sid}：exit_bindings 必须逐一对应命名出口。"
                         f"缺少 {sorted(stage['exits'].keys() - bindings.keys())}，"
                         f"多余 {sorted(bindings.keys() - stage['exits'].keys())}。")
    for name in stage["exits"]:
        for endpoint in bindings[name]:
            src, src_port = endpoint["from"], endpoint["from_port"]
            if port(src, src_port, output=True).layer != "exec":
                raise ValueError(f"{sid}.{src}.{src_port}：命名出口须绑定执行端口。")
            wire(src, src_port, _exit(sid, name), "exec_in", "exec")
            exit_sources.add(src)

    missing = [f"{local}.{p.name}" for local, spec in specs.items() for p in spec.outputs
               if p.layer == "exec" and p.authoring_connectable and (local, p.name) not in consumed]
    if missing:
        raise ValueError(f"{sid}：执行出口未连接 {', '.join(missing)}。")
    reachable = {entry}
    pending = [entry]
    while pending:
        for child in forwards[pending.pop()] - reachable:
            reachable.add(child)
            pending.append(child)
    can_exit = set(exit_sources)
    while True:
        additional = {src for src, children in forwards.items() if children & can_exit} - can_exit
        if not additional:
            break
        can_exit.update(additional)
    if ids.keys() - reachable or ids.keys() - can_exit:
        raise ValueError(f"{sid}：存在入口不可达或无法走到命名出口的节点 "
                         f"{sorted((ids.keys() - reachable) | (ids.keys() - can_exit))}。")
    stage["filled"] = True


def apply_outline_ai_fill(project, fill_payload, registry, *, source_path=None, scoped_stage=None):
    if isinstance(fill_payload, str):
        blocks = list(re.finditer(r"^[ \t]*```(?:json)?[ \t]*\r?\n([\s\S]*?)^[ \t]*```[ \t]*\r?$",
                                  fill_payload, re.IGNORECASE | re.MULTILINE))
        if len(blocks) > 1:
            raise ValueError("请保留一个 JSON 代码块，多个候选无法确定要组装哪一份。")
        try:
            data = json.loads(blocks[0].group(1) if blocks else fill_payload)
        except json.JSONDecodeError as exc:
            offset = fill_payload.count("\n", 0, blocks[0].start(1)) if blocks else 0
            raise ValueError(f"JSON 第 {offset + exc.lineno} 行、第 {exc.colno} 列：{exc.msg}") from exc
        fill_payload = data
    _validate(_FILL_VALIDATOR, fill_payload)
    if "task_outline" not in project.meta:
        raise ValueError("请先创建大纲步骤，再导入内部实现。")
    candidate = deepcopy(project)
    outline = candidate.meta["task_outline"]
    stages = _stage_contract(outline)
    selected = fill_payload["stages"]
    if scoped_stage is not None and set(selected) != {scoped_stage}:
        raise ValueError("只能填充当前阶段。")
    if selected.keys() - stages.keys():
        raise ValueError(f"大纲中不存在阶段 {sorted(selected.keys() - stages.keys())}。")
    candidate.nodes = [n for n in candidate.nodes if n.ui.get(_BODY) not in selected]
    replaced_edges = tuple(f"{_BODY}:{sid}:" for sid in selected)
    candidate.edges = [e for e in candidate.edges if not e.id.startswith(replaced_edges)]
    assembly = _Assembly(candidate, registry, scoped_stage=scoped_stage)
    for sid in stages:
        if sid in selected:
            _fill_stage(assembly, stages[sid], selected[sid])
    assembly.scaffold(outline, stages)
    assembly.update_policies()
    return _compile(candidate, registry, source_path)


def _compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def export_outline_ai_prompt(project, outline, registry, *, stage_id=None):
    stages = _stage_contract(deepcopy(outline))
    if stage_id is not None and stage_id not in stages:
        raise ValueError(f"大纲中不存在阶段 {stage_id}。")
    selected = [stages[stage_id]] if stage_id is not None else list(stages.values())
    lines = ["## 1. 全局大纲", f"入口 {outline['entry_stage_id']} · {outline['loop_mode']}"]
    for sid, stage in stages.items():
        routes = ", ".join(f"{n}({e['label']})→{e['target_stage_id']}" for n, e in stage["exits"].items())
        lines.append(f"- {sid} {stage['title']}：{stage['goal']}；持键 {','.join(stage['hold_keys']) or '无'}；{routes}")
    lines.extend(("", "## 2. 本次填充范围"))
    for stage in selected:
        lines.append(f"- {stage['stage_id']}：{stage['goal']}。入口绑定 exec_in；"
                     f"命名出口必须全部绑定：{', '.join(stage['exits'])}。"
                     f"持键 hold_keys={_compact(stage['hold_keys'])} 由组装器进入时按下、每个出口释放。")
    lines.append("内部只连本阶段节点；外层由大纲负责。循环中加入实际等待并保留失败出口。")
    lines.extend(("", "## 3. 可引用的工程资源"))
    key_fields = ("path", "file_path", "image_path", "x", "y", "width", "height", "roi", "coordinate_space",
                  "source_kind", "provider_id", "backend_id", "threshold", "window_binding_id",
                  "allowed_actions", "max_actions", "max_total_duration_ms")
    for resource in project.resources:
        fields = {k: resource.value[k] for k in key_fields if k in resource.value}
        if resource.resource_type == "weighted_action_pool":
            fields["actions"] = [{k: a[k] for k in ("id", "key", "semantic_action", "cooldown_ms") if k in a}
                                 for a in parse_actions(resource.value)]
        lines.append(f"- {resource.id} ({resource.resource_type}) {resource.name} {_compact(fields)}")
    if not project.resources:
        lines.append("当前没有资源。只生成不需要资源的节点。")
    lines.extend(("", "## 4. 正式 NodeSpec 速查", "格式 端口/层/类型，! 表示必需。"))
    for spec_id in FILL_SPECS:
        if not registry.has(spec_id):
            continue
        spec = registry.get(spec_id)
        inputs, outputs = [", ".join(f"{p.name}/{p.layer}/{p.port_type}{'!' if p.required else ''}"
                                      for p in ports if p.authoring_connectable) or "—"
                           for ports in (spec.inputs, spec.outputs)]
        params = ", ".join(f"{p.name}:{p.param_type}={_compact(p.default)}" for p in _editable_params(spec)) or "—"
        lines.append(f"- `{spec_id}` 入 [{inputs}] 出 [{outputs}] 参数 [{params}]")
    sample = selected[0]
    lines.extend(("", "## 5. 严格回填 JSON", f"仅返回 `{FILL_SCHEMA}` 对象或单个 JSON 代码块。"
                  "示例仅展示字段形状，节点和出口绑定须按第 2 段实际补齐。",
                  "每个执行输出只能有一个去向，所有输出需接到本阶段节点或命名出口。"
                  "数据线写在 edges；资源填写真实 ID，输出通道、监督策略和截图源只有一个候选时可省略。"
                  "勿生成 key_down/key_up 或真实输入授权。", "```json",
                  json.dumps({"schema": FILL_SCHEMA, "stages": {sample["stage_id"]: {
                      "nodes": [{"id": "step", "spec": "core.wait", "title": "等待", "params": {"seconds": 1},
                                 "resources": {}}],
                      "entry_node": "step", "edges": [],
                      "exit_bindings": {next(iter(sample["exits"])): [{"from": "step", "from_port": "success"}]},
                  }}}, ensure_ascii=False, indent=2), "```"))
    return "\n".join(lines)
