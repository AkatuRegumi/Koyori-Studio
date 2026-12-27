"""Editable projection of explicit conditional routes in a Saved Blueprint."""

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Project, BlueprintV2Watcher
from automation_studio.global_watcher_contract import GLOBAL_WATCHER_SCHEDULER_SETTING
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan

ExecPort = tuple[str, str]


class ConditionalTaskAuthoring:
    """Read and edit existing Exec ports, including canonical child interfaces."""

    def __init__(self, project: BlueprintV2Project, registry: NodeRegistry, source_path: Path):
        self.project = project
        self.registry = registry
        self.source_path = source_path
        self.nodes = {node.id: node for node in project.nodes if node.enabled}
        self.labels = {node.id: node.title or node.id for node in self.nodes.values()}
        self.conditions: dict[str, tuple[ExecPort, ExecPort, ExecPort]] = {}
        self.inputs: dict[ExecPort, str] = {}
        self.child_inputs: dict[str, dict[ExecPort, str]] = {}
        self.child_outputs: dict[str, dict[ExecPort, str]] = {}
        self.child_outcomes: dict[ExecPort, str] = {}
        self.routes: dict[ExecPort, list[BlueprintV2Edge]] = {}

        for edge in project.edges:
            if edge.kind == "exec" and edge.enabled:
                self.routes.setdefault((edge.src_node, edge.src_port), []).append(edge)
        for node in self.nodes.values():
            if not registry.has(node.spec):
                continue
            spec = registry.get(node.spec)
            entries = [port for port in spec.inputs if port.layer == "exec" and port.authoring_connectable]
            for port in entries:
                self.inputs[node.id, port.name] = f"{self.labels[node.id]} · {port.label} [{node.id}]"
            if spec.runtime and (spec.runtime.op in {"branch", "state_assert"} or "state_probe" in spec.capabilities):
                names = (spec.runtime.output_success, spec.runtime.output_failure)
                outputs = {port.name for port in spec.outputs if port.layer == "exec" and port.authoring_connectable}
                if len(entries) == 1 and outputs.issuperset(names):
                    self.conditions[node.id] = (
                        (node.id, entries[0].name),
                        (node.id, names[0]),
                        (node.id, names[1]),
                    )

        report = validate_canonical_subblueprint_instances(project, registry, source_path=source_path)
        instances = {instance.instance_id: instance for instance in project.subblueprint_instances if instance.enabled}
        for instance_id, resolved in report.resolved.items():
            if instance_id not in instances:
                continue
            name = (instances[instance_id].semantic_role_metadata.get("display_name")
                    or resolved.definition.name or instance_id)
            self.labels[instance_id] = name
            inputs = {}
            outputs = {}
            internal = {node.id: node for node in resolved.definition.nodes if node.enabled}
            for port in resolved.interface.ports:
                if port.edge_kind != "exec":
                    continue
                endpoint = (instance_id, port.interface_port_id)
                label = f"{name} · {port.display_name} [{port.interface_port_id}]"
                if port.direction == "output":
                    bindings = [b for b in resolved.interface.bindings if b.interface_port_id == port.interface_port_id]
                    if len(bindings) == 1:
                        binding = bindings[0]
                        node = internal.get(binding.internal_node_id)
                        runtime = registry.get(node.spec).runtime if node and registry.has(node.spec) else None
                        if runtime and binding.internal_port_id == runtime.output_success:
                            self.child_outcomes[endpoint] = "success"
                        elif runtime and binding.internal_port_id == runtime.output_failure:
                            self.child_outcomes[endpoint] = "failure"
                        elif binding.internal_port_id in {"cancelled", "canceled"}:
                            self.child_outcomes[endpoint] = "cancelled"
                (inputs if port.direction == "input" else outputs)[endpoint] = label
            self.inputs.update(inputs)
            if inputs and outputs:
                self.child_inputs[instance_id] = inputs
                self.child_outputs[instance_id] = outputs

    def route(self, source: ExecPort) -> ExecPort | None:
        edges = self.routes.get(source, [])
        if len(edges) > 1:
            raise ValueError(f"{source[0]}.{source[1]} 有多条启用的执行线。请在节点视图编辑。")
        if edges:
            return edges[0].dst_node, edges[0].dst_port
        return None

    def candidate(
        self,
        routes: Mapping[ExecPort, ExecPort | None],
        params: Mapping[str, Mapping[str, object]],
        *,
        watcher: BlueprintV2Watcher | None = None,
        removed_watcher_id: str = "",
    ) -> BlueprintV2Project:
        candidate = deepcopy(self.project)
        edges_by_id = {edge.id: edge for edge in candidate.edges}
        removed = set()
        for source, destination in routes.items():
            if self.route(source) == destination:
                continue
            if destination is not None and destination not in self.inputs:
                raise ValueError(f"目标执行端口不可用：{destination[0]}.{destination[1]}")
            existing = self.routes.get(source, [])
            if existing:
                edge = edges_by_id[existing[0].id]
                if destination is None:
                    removed.add(edge.id)
                else:
                    edge.dst_node, edge.dst_port = destination
            elif destination is not None:
                candidate.edges.append(BlueprintV2Edge(
                    f"edge_{uuid4().hex}", "exec", *source, *destination,
                ))
        if removed:
            candidate.edges = [edge for edge in candidate.edges if edge.id not in removed]
        for node in candidate.nodes:
            node.params.update(params.get(node.id, {}))
        if watcher is not None or removed_watcher_id:
            by_id = {row.id: row for row in candidate.watchers}
            if removed_watcher_id:
                by_id.pop(removed_watcher_id)
            if watcher is not None:
                by_id[watcher.id] = watcher
                if watcher.enabled:
                    candidate.settings[GLOBAL_WATCHER_SCHEDULER_SETTING] = True
            candidate.watchers = list(by_id.values())
        compile_blueprint_v2_to_runtime_plan(candidate, self.registry, source_path=self.source_path)
        return candidate
