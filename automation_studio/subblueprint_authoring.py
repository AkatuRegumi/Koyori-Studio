"""Normal child authoring, using canonical identities, interfaces and saved refs.

New definitions are durable assets. Parent undo only removes the reference/instance,
never the definition file; redo can therefore safely restore shared instances.
Ordinary Blueprint conversion stays beside its source, preserving every relative
resource and nested reference. No implicit cross-volume copy is performed.
"""
from copy import deepcopy
from dataclasses import replace
import os
from pathlib import Path
import re
from uuid import uuid4

from automation_studio.blueprint_v2 import (
    BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview, validate_blueprint_definition_document,
)
from automation_studio.canonical_interface_authoring import (
    make_empty_canonical_interface, publish_internal_endpoint,
    enumerate_internal_interface_endpoints, apply_canonical_interface_definition,
)
from automation_studio.canonical_parent_instance_authoring import (
    plan_canonical_parent_instance_creation, apply_canonical_parent_instance_creation,
    suggest_reference_id,
)
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.project_editing_identity import (
    materialize_project_editing_identity, duplicate_project_with_new_identity,
)
from automation_studio.subblueprint_gateways import ENTRY, RETURN


def unique_definition_path(folder, name):
    stem = re.sub(r"[^\w-]+", "_", str(name), flags=re.UNICODE).strip("._ ")[:60] or "module"
    # Prefix avoids Windows reserved filenames; UUID prevents identity collisions.
    return Path(folder) / f"module_{stem}_{uuid4().hex[:12]}.blueprint_v2.json"


def _publish_exec(project, registry, input_endpoint, outputs):
    definition = make_empty_canonical_interface(project)
    endpoints = {(e.node_id, e.internal_port_id, e.direction): e
                 for e in enumerate_internal_interface_endpoints(project, registry)}
    definition = publish_internal_endpoint(definition, endpoints[(*input_endpoint, "input")],
                                           interface_port_id="begin", display_name="开始")
    for index, key in enumerate(outputs):
        definition = publish_internal_endpoint(definition, endpoints[(*key, "output")],
            interface_port_id="completed" if len(outputs) == 1 else f"exit_{index + 1}",
            display_name="完成" if len(outputs) == 1 else f"{key[0]} · {key[1]}")
    return apply_canonical_interface_definition(project, definition, registry)


def new_blank_definition(name, registry):
    child = BlueprintV2Project(name=name, entry_node="entry", nodes=[
        BlueprintV2Node("entry", ENTRY, "开始 · 连接内部执行路径", Position(0, 100)),
        BlueprintV2Node("completed", RETURN, "完成 · 连接内部执行来源", Position(650, 100)),
    ])
    materialize_project_editing_identity(child)
    _publish_exec(child, registry, ("entry", "exec_in"), [("completed", "success")])
    return child


def validate_saved_definition_assets(path):
    """Use the existing resource audit; only declared file/reference fields block.

    The audit also offers heuristic navigation for arbitrary strings. A log
    message resembling a path must not become an asset admission rule here.
    """
    from automation_studio.resource_manager import audit_project_resources, PATH_KEYS
    seen = set()
    def check(current):
        current = Path(current).resolve()
        if current in seen:
            return
        seen.add(current)
        project = load_blueprint_v2(current)
        report = audit_project_resources(current, strict_missing=True)
        missing = [r for r in report.references if not r.exists and (
            r.reference_kind == "resource_id" or
            (r.reference_kind == "path" and r.field_path.rsplit(".", 1)[-1] in PATH_KEYS))]
        if missing:
            raise ValueError("蓝图资源缺失，请通过现有资源管理器修复后再插入：\n" +
                             "\n".join(f"{r.owner_id}.{r.field_path}: {r.value}" for r in missing))
        references = {r.id: r for r in project.subblueprints}
        for instance in project.subblueprint_instances:
            ref = references.get(instance.definition_ref)
            if ref is not None and ref.enabled:
                check(current.parent / ref.path)
    check(path)


def adapt_ordinary_definition(source_path, registry):
    """Return an independent candidate + exact execution boundary for confirmation.

    Never choose an arbitrary first/last node: input is the saved entry; outputs
    are reachable, unconnected, authoring-connectable success/control endpoints.
    Failure terminals remain failures, not false completion signals.
    """
    source = Path(source_path).resolve()
    original = load_blueprint_v2(source)
    compile_blueprint_authoring_preview(original, registry, source_path=source)
    validate_saved_definition_assets(source)
    clone = duplicate_project_with_new_identity(original)
    entry = clone.node_map().get(clone.entry_node)
    if entry is None:
        instance = next((i for i in clone.subblueprint_instances if i.instance_id == clone.entry_node), None)
        inputs = [p for p in instance.pinned_interface_snapshot.ports
                  if p.direction == "input" and p.edge_kind == "exec"] if instance and instance.pinned_interface_snapshot else []
        if len(inputs) != 1:
            raise ValueError("无法证明原始实例入口；请先在高级接口管理中明确调用边界。")
        key = "entry_" + uuid4().hex[:12]
        entry = BlueprintV2Node(key, ENTRY, "开始", Position(-250, 0))
        clone.nodes.append(entry)
        clone.edges.append(BlueprintV2Edge("edge_" + uuid4().hex, "exec", key, "success", clone.entry_node, inputs[0].interface_port_id))
        clone.entry_node = key
    if entry.spec == "core.start":
        entry.spec = ENTRY  # same success edges; compiled away, never a fake return
    inputs = [p for p in registry.get(entry.spec).inputs if p.layer == "exec" and p.authoring_visible]
    if len(inputs) != 1:
        raise ValueError("入口有多个或没有可调用执行端口，请先通过高级接口管理明确边界。")
    queue, seen = [entry.id], set()
    active_edges = [e for e in clone.edges if e.enabled and e.kind == "exec"]
    while queue:
        item = queue.pop()
        if item in seen:
            continue
        seen.add(item)
        queue.extend(e.dst_node for e in active_edges if e.src_node == item)
    endpoints = enumerate_internal_interface_endpoints(clone, registry, direction="output")
    outputs = [(e.node_id, e.internal_port_id) for e in endpoints
               if e.node_id in seen and e.edge_kind == "exec" and e.internal_port_id != "failure"
               and not any(x.src_node == e.node_id and x.src_port == e.internal_port_id for x in active_edges)]
    for instance in clone.subblueprint_instances:
        if instance.instance_id not in seen or not instance.pinned_interface_snapshot:
            continue
        for port in instance.pinned_interface_snapshot.ports:
            if port.direction == "output" and port.edge_kind == "exec" and port.interface_port_id != "failure" and not any(
                e.src_node == instance.instance_id and e.src_port == port.interface_port_id for e in active_edges
            ):
                outputs.append((instance.instance_id, port.interface_port_id))
    if not outputs:
        raise ValueError("没有可证明的正常执行出口；不会把失败、循环或终止节点伪装为完成。")
    input_endpoint = (entry.id, inputs[0].name)
    # Exact return NodeSpecs also allow a terminal nested instance to be
    # published without pretending an instance is an ordinary NodeSpec endpoint.
    returns = []
    for index, (node_id, port) in enumerate(outputs):
        key = "return_" + uuid4().hex[:12]
        clone.nodes.append(BlueprintV2Node(key, RETURN, f"完成 · {node_id}.{port}",
                                            Position(900, index * 170)))
        clone.edges.append(BlueprintV2Edge("edge_" + uuid4().hex, "exec", node_id, port, key, "exec_in"))
        returns.append((key, "success"))
    outputs = returns
    _publish_exec(clone, registry, input_endpoint, outputs)
    return clone, input_endpoint, tuple(outputs)


def validate_adapted_boundary(candidate, registry, input_endpoint, outputs):
    definition = apply_canonical_interface_definition(candidate, candidate.blueprint_interface, registry)
    ports = {p.interface_port_id: p for p in definition.ports}
    actual_inputs = {(b.internal_node_id, b.internal_port_id) for b in definition.bindings
                     if ports[b.interface_port_id].direction == "input" and ports[b.interface_port_id].edge_kind == "exec"}
    actual_outputs = {(b.internal_node_id, b.internal_port_id) for b in definition.bindings
                      if ports[b.interface_port_id].direction == "output" and ports[b.interface_port_id].edge_kind == "exec"}
    if actual_inputs != {input_endpoint} or actual_outputs != set(outputs):
        raise ValueError("适配接口必须保留原始执行入口及全部正常出口；不能跳过内部控制流。")


def publish_definition_and_plan(parent, *, parent_path, target, child, registry, position=None):
    """Publish validated bytes before exposing the parent mutation. Never overwrite.

    A hard-link publish is exclusive/atomic on the same volume. Failure leaves
    parent untouched; any newly published definition remains a valid independent
    saved asset, never a partially committed reference.
    """
    target, parent_path = Path(target).resolve(), Path(parent_path).resolve()
    try:
        os.path.relpath(target, parent_path.parent)
    except ValueError as exc:
        raise ValueError("跨磁盘子蓝图引用不可用。请先用正式导入将定义和依赖迁入同一磁盘，再插入。") from exc
    if target.exists():
        raise FileExistsError("子蓝图文件已存在，不会覆盖：" + str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        save_blueprint_v2(child, temporary)
        saved = load_blueprint_v2(temporary)
        validate_blueprint_definition_document(saved, registry, source_path=target).require_ok()
        plan = plan_canonical_parent_instance_creation(parent, parent_path=parent_path,
            child_path=temporary, registry=registry, position=position,
            reference_id=suggest_reference_id(parent, target), display_name=child.name)
        candidate = deepcopy(parent)
        apply_canonical_parent_instance_creation(candidate, plan)
        report = validate_canonical_subblueprint_instances(candidate, registry, source_path=parent_path)
        if not report.ok:
            raise ValueError("\n".join(i.format() for i in report.issues))
        reference = deepcopy(plan.reference)
        reference.path = os.path.relpath(target, parent_path.parent).replace("\\", "/")
        os.link(temporary, target)
        return replace(plan, child_path=target, reference=reference)
    finally:
        temporary.unlink(missing_ok=True)
