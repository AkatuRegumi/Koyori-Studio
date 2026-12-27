"""Typed authoring gateways, eliminated by the canonical compiler (never Runner ops)."""
from copy import deepcopy

from automation_studio.nodes.specs import (
    NodeSpec, PortSpec, ExecutionContextCompatibility, KNOWN_EXECUTION_CONTEXTS,
)

ENTRY = "core.subblueprint_entry"
RETURN = "core.subblueprint_return"
GATEWAYS = {ENTRY, RETURN}


def subblueprint_gateway_specs():
    return [NodeSpec(
        spec_id=key, label=label, category="子蓝图",
        description="正式执行网关；编译期消解。必须连接真实内部路径，未完成定义不能运行。",
        inputs=[PortSpec("exec_in", "执行", "exec", "input", "exec")],
        outputs=[PortSpec("success", "继续" if key == ENTRY else "完成", "exec", "output", "exec")],
        role_tags=["composition_gateway"],
        capabilities=["not_runtime_node"],
        execution_compatibility=ExecutionContextCompatibility(
            supported_contexts=tuple(sorted(KNOWN_EXECUTION_CONTEXTS - {"manual_preview"}))),
    ) for key, label in [(ENTRY, "子蓝图 · 开始"), (RETURN, "子蓝图 · 完成")]]


def lower_subblueprint_gateways(project, registry):
    """Contract exec edges through gateways without creating an executable noop.

    Authoring validation intentionally permits disconnected drafts. Execution
    compilation rejects incomplete gateways, cycles of gateways and empty bodies.
    Existing documents without gateways are returned untouched.
    """
    gateways = {n.id: n for n in project.nodes if n.spec in GATEWAYS}
    if not gateways:
        return project
    outgoing = {}
    incoming = {}
    for e in project.edges:
        if e.enabled and e.kind == "exec":
            outgoing.setdefault(e.src_node, []).append(e)
            incoming.setdefault(e.dst_node, []).append(e)
    def reject(reason):
        raise ValueError("SUBBLUEPRINT_BODY_INCOMPLETE: 子蓝图尚未完成，不能执行：" + reason)
    for key, node in gateways.items():
        if not node.enabled:
            reject("执行网关被禁用")
        if node.spec == ENTRY:
            exits = outgoing.get(key, [])
            if len(exits) != 1:
                reject("开始网关必须连接一个真实内部节点")
            first, trail = exits[0].dst_node, {key}
            while first in gateways:
                if first in trail or gateways[first].spec != ENTRY:
                    reject("开始网关没有真实内部路径，或网关存在循环")
                trail.add(first)
                following = outgoing.get(first, [])
                if len(following) != 1:
                    reject("嵌套开始网关必须具有唯一真实后继")
                first = following[0].dst_node
            # Require a reachable explicit completion, rather than an unrelated
            # disconnected Return node making a draft look complete.
            seen, queue = set(), [exits[0].dst_node]
            while queue:
                item = queue.pop()
                if item in seen:
                    continue
                seen.add(item)
                queue.extend(e.dst_node for e in outgoing.get(item, []))
            if not any(g in seen and gateways[g].spec == RETURN for g in gateways):
                reject("内部路径尚未连接完成网关")
            nodes = project.node_map()
            if not any(item in nodes and nodes[item].enabled and item not in gateways
                       and registry.has(nodes[item].spec)
                       and registry.get(nodes[item].spec).runtime is not None
                       and registry.get(nodes[item].spec).runtime.op != "noop" for item in seen):
                reject("内部路径只有空标记，没有真实执行节点")
        elif not incoming.get(key):
            reject("完成网关没有内部执行来源")
    result = deepcopy(project)
    def destinations(target, trail=()):
        if target not in gateways:
            return [(target, None)]
        if target in trail:
            reject("网关存在循环")
        found = []
        for e in outgoing.get(target, []):
            for dst, port in destinations(e.dst_node, trail + (target,)):
                found.append((dst, port or e.dst_port))
        return found
    edges = []
    for e in project.edges:
        if e.src_node in gateways:
            continue
        if e.dst_node not in gateways:
            edges.append(deepcopy(e))
            continue
        if e.kind != "exec":
            reject("网关只允许执行连线")
        for index, (target, port) in enumerate(destinations(e.dst_node)):
            edge = deepcopy(e)
            edge.id = e.id if index == 0 else f"{e.id}_gateway_{index}"
            edge.dst_node, edge.dst_port = target, port
            edges.append(edge)
    if result.entry_node in gateways:
        targets = destinations(result.entry_node)
        if len(targets) != 1:
            reject("独立入口必须解析为一个真实节点")
        result.entry_node = targets[0][0]
    result.nodes = [n for n in result.nodes if n.id not in gateways]
    result.edges = edges
    # The saved interface remains pinned to real gateway NodeSpecs. This is only
    # the compiler's lowered copy, not a mutation of the author's definition.
    if result.blueprint_interface is not None and any(
        b.internal_node_id in gateways for b in result.blueprint_interface.bindings
    ):
        result.blueprint_interface = None
    return result
