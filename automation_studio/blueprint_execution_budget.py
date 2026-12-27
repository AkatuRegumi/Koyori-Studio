"""Read saved execution bounds and estimate steps without running the blueprint."""
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from automation_studio.nodes import default_registry
from automation_studio.canonical_hierarchical_compiler import flatten_canonical_subblueprint_composition
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.subblueprint_gateways import lower_subblueprint_gateways

HARD_LIMIT = 100_000
DEFAULT_STEPS = 100


def saved_run_timeout_ms(settings: Mapping[str, Any]) -> int:
    """Interpret the saved timeout as used by RunControl when there is no override."""
    try:
        return max(0, int(float(settings.get("run_timeout_ms", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass
class ExecutionBudgetAnalysis:
    required: int
    source: str
    contributions: list[dict] = field(default_factory=list)
    diagnostics: list[str] = field(default_factory=list)
    configured: int | None = None

    def describe(self):
        lines = [f"预算来源：{self.source}", f"推导上界 / 保守需要：{self.required} 步；硬上限：{HARD_LIMIT}"]
        if self.configured is not None:
            lines.append(f"当前显式 settings.max_steps：{self.configured}（优先生效，不自动覆盖）")
        for row in sorted(self.contributions, key=lambda r: r["steps"], reverse=True)[:12]:
            lines.append(f"{row['name']}：{row['steps']} 步 · {row['detail']}")
        lines.extend(self.diagnostics)
        lines.append("步数是 Runner 的节点预算，不能换算成输入次数或运行时长。请在“运行配置与预算…”中调整。")
        return "\n".join(lines)


def strongly_connected_components(vertices, graph):
    """Iterative Kosaraju; large canvases must not depend on Python recursion depth."""
    seen, order = set(), []
    for start in sorted(vertices):
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(sorted(graph.get(start, ())))) ]
        while stack:
            node, children = stack[-1]
            nxt = next(children, None)
            if nxt is None:
                order.append(node); stack.pop()
            elif nxt not in seen:
                seen.add(nxt); stack.append((nxt, iter(sorted(graph.get(nxt, ())))))
    reverse = {n: set() for n in vertices}
    for src in vertices:
        for dst in graph.get(src, ()):
            reverse[dst].add(src)
    seen, result = set(), []
    for start in reversed(order):
        if start in seen:
            continue
        component, queue = set(), [start]
        seen.add(start)
        while queue:
            node = queue.pop(); component.add(node)
            for nxt in reverse[node] - seen:
                seen.add(nxt); queue.append(nxt)
        result.append(component)
    return result


def _longest_dag(vertices, graph, weights=None):
    degrees = {n: 0 for n in vertices}
    for src in vertices:
        for dst in graph.get(src, ()):
            degrees[dst] += 1
    queue = deque(sorted(n for n, count in degrees.items() if not count))
    order = []
    while queue:
        n = queue.popleft(); order.append(n)
        for dst in graph.get(n, ()):
            degrees[dst] -= 1
            if not degrees[dst]:
                queue.append(dst)
    if len(order) != len(vertices):
        return None
    result = {}
    for node in reversed(order):
        weight = 1 if weights is None else weights.get(node, 0)
        result[node] = weight + max((result[d] for d in graph.get(node, ())), default=0)
    return result


def imported_capability_repeat_budget(plan, scopes, imports):
    """Count repeated invocations of imported capabilities in a bounded parent cycle."""
    gates = {
        node.id: node.params["max_cycles"]
        for node in plan.nodes
        if node.enabled and node.op == "bounded_cycle_gate" and not node.provenance.get("instance_path")
    }
    if not gates:
        return len(scopes), 0

    # A published child contributes its budget once per invocation, regardless
    # of the control flow within that exact revision.
    owner = {}
    for node in plan.nodes:
        path = node.provenance.get("instance_path", "")
        while path and path not in imports:
            path = path.rpartition("/")[0]
        owner[node.id] = path or node.id
    graph = {key: set() for key in owner.values()}
    continue_edges = {gate: set() for gate in gates}
    remaining = {key: set() for key in graph}
    for edge in plan.edges:
        if not edge.enabled or edge.kind != "exec":
            continue
        src, dst = owner[edge.src_node], owner[edge.dst_node]
        if src == dst and src in imports:
            continue
        graph[src].add(dst)
        if src in gates and edge.src_port == "continue":
            continue_edges[src].add(dst)
        else:
            remaining[src].add(dst)

    waits = {
        node.id: round(float(node.params["seconds"]) * 1000)
        for node in plan.nodes
        if node.enabled and node.op == "wait" and owner[node.id] == node.id
    }
    invocations, wait_ms = len(scopes), 0
    for component in strongly_connected_components(graph, graph):
        repeated_scopes = scopes & component
        component_gates = gates.keys() & component
        if not repeated_scopes or not component_gates:
            continue
        within = {node: remaining[node] & component for node in component}
        call_lengths = _longest_dag(component, within, dict.fromkeys(repeated_scopes, 1))
        if call_lengths is None:
            continue
        wait_lengths = _longest_dag(component, within, waits)
        wait_ms += sum(waits.get(node, 0) for node in component)
        for gate in component_gates:
            destinations = continue_edges[gate] & component
            invocations += gates[gate] * max((call_lengths[node] for node in destinations), default=0)
            wait_ms += gates[gate] * max((wait_lengths[node] for node in destinations), default=0)
    return invocations, wait_ms


def analyze_control_flow(project, registry=None, *, extra_exec_edges=()):
    registry = registry or default_registry()
    project = lower_subblueprint_gateways(project, registry)
    nodes = {n.id: n for n in project.nodes if registry.has(n.spec) and registry.get(n.spec).runtime is not None}
    graph = {n: set() for n in nodes}
    exec_edges = [e for e in (*project.edges, *extra_exec_edges)
                  if e.enabled and e.kind == "exec" and e.src_node in nodes and e.dst_node in nodes]
    for e in exec_edges:
        graph[e.src_node].add(e.dst_node)
    reachable, queue = set(), [project.entry_node] if project.entry_node in nodes else list(nodes)
    while queue:
        n = queue.pop()
        if n in reachable:
            continue
        reachable.add(n); queue.extend(graph[n] - reachable)
    contributions, unknown, total, outside = [], [], 8, 0
    components = strongly_connected_components(reachable, graph)
    component_index = {n: index for index, component in enumerate(components) for n in component}
    component_edges = [[] for _ in components]
    for edge in exec_edges:
        index = component_index.get(edge.src_node)
        if index is not None and component_index.get(edge.dst_node) == index:
            component_edges[index].append(edge)
    for component_id, component in enumerate(components):
        cyclic = len(component) > 1 or any(n in graph[n] for n in component)
        if not cyclic:
            total += 1
            outside += 1
            continue
        bounded = {}
        for n in component:
            node = nodes[n]
            raw = node.params.get("max_cycles", registry.get(node.spec).param_defaults().get("max_cycles", 1))
            if node.enabled and node.spec == "orchestrator.bounded_cycle_gate" and isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                bounded[n] = raw
        remaining = {n: set() for n in component}
        budget_edges = []
        for edge in component_edges[component_id]:
            if edge.src_node in bounded and edge.src_port == "continue":
                budget_edges.append(edge)
            else:
                remaining[edge.src_node].add(edge.dst_node)
        lengths = _longest_dag(component, remaining)
        if lengths is None or not budget_edges:
            unknown.append("循环缺少可证明的有限闸门：" + ", ".join(sorted(component)[:6]))
            continue
        # Every traversal partitions into DAG segments at 'continue' edges.
        # Each gate's persisted monotone counter permits at most max_cycles such
        # segments over the *entire* Run. Outside-SCC nodes are never multiplied.
        weight = len(component)
        for edge in budget_edges:
            cost = bounded[edge.src_node] * lengths[edge.dst_node]
            weight += cost
            contributions.append({"name": f"{nodes[edge.src_node].title or edge.src_node} ({edge.src_node})", "steps": cost,
                "detail": f"{bounded[edge.src_node]} 次 × 最长内部段 {lengths[edge.dst_node]}；循环分量 {len(component)} 节点"})
        total += weight
    if outside:
        contributions.append({"name": "循环外可达节点", "steps": outside, "detail": "分支保守覆盖，只计一次，不随周期数重复"})
    if any(registry.get(n.spec).runtime.op in {"variable_set", "variable_add"}
           and str(n.params.get("name", "")).startswith("__bounded_cycle_gate__") for n in nodes.values()):
        unknown.append("存在保留计数状态引用，不能证明计数单调且不被用户逻辑重置。")
    if unknown:
        return ExecutionBudgetAnalysis(HARD_LIMIT, "UNKNOWN_CONTROL_FLOW / HARD_CAP", contributions,
            unknown + ["不承诺在预算内完成；唯一 Runner 仍在硬上限终止。请显式配置有限控制流或预算。"])
    return ExecutionBudgetAnalysis(max(DEFAULT_STEPS, total), "CONSERVATIVE_SCC_CONTROL_FLOW", contributions,
        ["分支取保守覆盖，非精确运行次数；独立的循环外节点只计一次。"])


def analyze_saved_execution_budget(project, source_path, registry=None):
    registry = registry or default_registry()
    source_path = Path(source_path).resolve()
    composition = (flatten_canonical_subblueprint_composition(project, registry, source_path=source_path)
                   if project.subblueprint_instances else None)
    report = analyze_control_flow(
        composition.project if composition else project, registry,
        extra_exec_edges=composition.recognition_miss_edges if composition else (),
    )
    floors = []
    def visit(current, path, prefix="", stack=()):
        if path in stack or len(stack) > 32:
            raise ValueError("SAVED_BLUEPRINT_RECURSIVE_BUDGET: 子定义递归或超出层级限制")
        resolved = validate_canonical_subblueprint_instances(current, registry, source_path=path)
        for instance in current.subblueprint_instances:
            child = resolved.resolved.get(instance.instance_id)
            if not instance.enabled or child is None:
                continue
            key = f"{prefix}/{instance.instance_id}".strip("/")
            if "max_steps" in child.definition.settings:
                raw = child.definition.settings["max_steps"]
                if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= HARD_LIMIT:
                    raise ValueError("SAVED_BLUEPRINT_MAX_STEPS_INVALID: " + key)
                floors.append({"name": key, "steps": raw, "detail": "已保存子定义显式预算保守贡献，未覆盖其配置"})
            visit(child.definition, child.definition_path, key, (*stack, path))
    visit(project, source_path)
    if floors:
        report.required = max(report.required, DEFAULT_STEPS + sum(r["steps"] for r in floors))
        report.contributions.extend(floors)
        report.diagnostics.append("保留既有子定义显式预算贡献；组合运行只有根 Runner 的一个总预算。")
    report.configured = project.settings.get("max_steps")
    return report
