from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceBinding,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    BlueprintV2Watcher,
)
from automation_studio.capability_recovery import (
    RECOVERABLE_RECOGNITION_SPECS, RECOVERY_BUDGET, RECOVERY_CLOSURE, RECOVERY_COUNTER, RECOVERY_ENTRY, RECOVERY_PORT,
)
from automation_studio.canonical_subblueprint_instance import (
    ResolvedCanonicalSubBlueprintInstance,
    validate_canonical_subblueprint_instances,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.subblueprint_contract import SUBBLUEPRINT_CALL_SPEC
from automation_studio.typed_resource_composition import (
    TYPED_RESOURCE_HIERARCHICAL_CONTRACT,
    canonicalize_typed_resource_composition,
)

CANONICAL_HIERARCHICAL_FLATTENING_SCHEMA = (
    "canonical_hierarchical_static_flattening_v0_1"
)
CANONICAL_HIERARCHICAL_NAMESPACE_SEPARATOR = "/"
CANONICAL_HIERARCHICAL_PROVENANCE_SCHEMA = "canonical_hierarchical_provenance_v0_1"


@dataclass(frozen=True)
class HierarchicalCompileIssue:
    code: str
    message: str
    root_document_id: str = ""
    instance_path: str = ""
    definition_document_id: str = ""
    source_node: str = ""
    source_port: str = ""
    edge_id: str = ""


class HierarchicalCompileError(ValueError):
    @staticmethod
    def _format_issue(item: HierarchicalCompileIssue) -> str:
        context: list[str] = []
        if item.instance_path:
            context.append(f"instance={item.instance_path}")
        if item.source_port:
            context.append(f"port={item.source_port}")
        if item.edge_id:
            context.append(f"edge={item.edge_id}")
        if item.definition_document_id:
            context.append(f"definition={item.definition_document_id}")
        suffix = f" ({', '.join(context)})" if context else ""
        return f"{item.code}{suffix}: {item.message}"

    def __init__(self, issues: list[HierarchicalCompileIssue]) -> None:
        if not issues:
            raise ValueError("HierarchicalCompileError requires at least one issue")
        self.issues = tuple(issues)
        super().__init__(
            "Canonical hierarchical flattening failed:\n"
            + "\n".join(self._format_issue(item) for item in issues)
        )


@dataclass(frozen=True)
class RuntimeOverrideInstruction:
    instance_path: str
    flat_node_id: str
    internal_port_id: str
    edge_kind: str
    port_type: str
    value: Any
    source: str
    local_resource_ids: tuple[str, ...] = ()
    resource_prefix: str = ""
    local_resource_map: tuple[tuple[str, str], ...] = ()


@dataclass
class FlattenedCanonicalComposition:
    project: BlueprintV2Project
    root_document_id: str = ""
    root_definition_document_id: str = ""
    source_map: dict[str, dict[str, str]] = field(default_factory=dict)
    edge_source_map: dict[str, dict[str, str]] = field(default_factory=dict)
    resource_source_map: dict[str, dict[str, str]] = field(default_factory=dict)
    watcher_source_map: dict[str, dict[str, str]] = field(default_factory=dict)
    instance_map: dict[str, dict[str, str]] = field(default_factory=dict)
    overrides: list[RuntimeOverrideInstruction] = field(default_factory=list)
    recognition_miss_edges: list[BlueprintV2Edge] = field(default_factory=list)
    definition_count: int = 0



def _root_document_identity(project: BlueprintV2Project, source_path: Path) -> str:
    if project.blueprint_interface is not None:
        value = str(project.blueprint_interface.definition_document_id or "").strip()
        if value:
            return value
    editing_identity = getattr(project, "project_editing_identity", None)
    project_uid = str(getattr(editing_identity, "project_uid", "") or "").strip()
    if project_uid:
        return f"project_uid:{project_uid}"
    for key in ("root_document_id", "document_id", "blueprint_document_id"):
        value = str((project.meta or {}).get(key, "") or "").strip()
        if value:
            return value
    return f"source_path:{source_path.resolve(strict=False).as_posix()}"


def _provenance(
    *,
    root_document_id: str,
    instance_path: str,
    definition_document_id: str,
    source_node_id: str = "",
    source_port_id: str = "",
    source_edge_id: str = "",
) -> dict[str, str]:
    return {
        "schema": CANONICAL_HIERARCHICAL_PROVENANCE_SCHEMA,
        "root_document_id": str(root_document_id or ""),
        "instance_path": str(instance_path or ""),
        "definition_document_id": str(definition_document_id or ""),
        "source_node_id": str(source_node_id or ""),
        "source_port_id": str(source_port_id or ""),
        "source_edge_id": str(source_edge_id or ""),
    }

def _qualify(prefix: str, local_id: str) -> str:
    prefix = str(prefix or "").strip(CANONICAL_HIERARCHICAL_NAMESPACE_SEPARATOR)
    local_id = str(local_id or "")
    return (
        f"{prefix}{CANONICAL_HIERARCHICAL_NAMESPACE_SEPARATOR}{local_id}"
        if prefix
        else local_id
    )


def _rewrite_local_resource_refs(value: Any, mapping: dict[str, str]) -> Any:
    if isinstance(value, list):
        return [_rewrite_local_resource_refs(item, mapping) for item in value]
    if isinstance(value, tuple):
        return tuple(_rewrite_local_resource_refs(item, mapping) for item in value)
    if isinstance(value, dict):
        # Only outer resource references are namespaced. A local ID can also be
        # a literal such as the approved coordinate-space value "capture".
        reference_fields = {"resource_id", "capture_source_id", "template_resource_id",
                            "template_image", "yolo_model", "roi"}
        return {
            key: (mapping.get(item, item) if key in reference_fields and isinstance(item, str)
                  else _rewrite_local_resource_refs(item, mapping))
            for key, item in value.items()
        }
    return copy.deepcopy(value)


def _binding_map(
    resolved: ResolvedCanonicalSubBlueprintInstance,
) -> dict[str, BlueprintInterfaceBinding]:
    return {
        str(item.interface_port_id): item
        for item in resolved.interface.bindings
        if str(item.interface_port_id)
    }


def _input_port_map(
    resolved: ResolvedCanonicalSubBlueprintInstance,
) -> dict[str, BlueprintInterfacePort]:
    return {
        str(item.interface_port_id): item
        for item in resolved.interface.ports
        if item.direction == "input" and str(item.interface_port_id)
    }


def flatten_canonical_subblueprint_composition(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path,
    max_depth: int = 32,
) -> FlattenedCanonicalComposition:
    root_path = Path(source_path).resolve(strict=False)
    issues: list[HierarchicalCompileIssue] = []
    flat_nodes: list[BlueprintV2Node] = []
    flat_edges: list[BlueprintV2Edge] = []
    flat_resources: list[BlueprintV2Resource] = []
    flat_watchers: list[BlueprintV2Watcher] = []
    root_document_id = _root_document_identity(project, root_path)
    source_map: dict[str, dict[str, str]] = {}
    edge_source_map: dict[str, dict[str, str]] = {}
    resource_source_map: dict[str, dict[str, str]] = {}
    resource_runtime_facts: dict[str, dict[str, Any]] = {}
    watcher_source_map: dict[str, dict[str, str]] = {}
    instance_map: dict[str, dict[str, str]] = {}
    overrides: list[RuntimeOverrideInstruction] = []
    used_node_ids: set[str] = set()
    used_edge_ids: set[str] = set()
    used_resource_ids: set[str] = set()
    used_watcher_ids: set[str] = set()
    visited_definitions: set[str] = set()

    def add_unique(kind: str, value: str, used: set[str], *, path: str) -> bool:
        if value in used:
            issues.append(
                HierarchicalCompileIssue(
                    code="CANONICAL_HIERARCHICAL_DUPLICATE_NAMESPACED_ID",
                    message=f"duplicate {kind} identity after namespacing: {value!r}",
                    root_document_id=root_document_id,
                    instance_path=path,
                    source_node=value,
                )
            )
            return False
        used.add(value)
        return True

    def local_report(
        current: BlueprintV2Project,
        current_path: Path,
        *,
        prefix: str,
        definition_document_id: str,
    ):
        report = validate_canonical_subblueprint_instances(
            current,
            registry,
            source_path=current_path,
            max_depth=max(1, int(max_depth)),
        )
        if not report.ok:
            for item in report.issues:
                issues.append(
                    HierarchicalCompileIssue(
                        code=item.code,
                        message=item.message,
                        root_document_id=root_document_id,
                        instance_path=_qualify(prefix, item.instance_id) if item.instance_id else prefix,
                        definition_document_id=definition_document_id,
                        source_node=item.instance_id,
                        source_port=item.port_id,
                        edge_id=_qualify(prefix, item.edge_id) if item.edge_id else "",
                    )
                )
        return report

    def visit(
        current: BlueprintV2Project,
        current_path: Path,
        prefix: str,
        *,
        inherited_enabled: bool,
        depth: int,
        definition_document_id: str,
    ) -> str:
        if depth > max(1, int(max_depth)):
            issues.append(
                HierarchicalCompileIssue(
                    code="CANONICAL_HIERARCHICAL_MAX_DEPTH_EXCEEDED",
                    message=f"composition depth exceeds max_depth={max_depth}",
                    root_document_id=root_document_id,
                    instance_path=prefix,
                    definition_document_id=definition_document_id,
                )
            )
            return ""

        if any(node.spec == SUBBLUEPRINT_CALL_SPEC for node in current.nodes):
            issues.append(
                HierarchicalCompileIssue(
                    code="CANONICAL_HIERARCHICAL_LEGACY_CALL_NODE_NOT_SUPPORTED",
                    message=(
                        "legacy subblueprint.call cannot participate in canonical static "
                        "composition; use canonical SubBlueprint instances only"
                    ),
                    root_document_id=root_document_id,
                    instance_path=prefix,
                    definition_document_id=definition_document_id,
                )
            )

        normalized_path = str(current_path.resolve(strict=False))
        visited_definitions.add(normalized_path)
        report = local_report(
            current,
            current_path,
            prefix=prefix,
            definition_document_id=definition_document_id,
        )
        resolved_instances = report.resolved

        local_resource_map = {
            str(item.id): _qualify(prefix, item.id) for item in current.resources
        }

        def rebase_template_path(params: dict[str, Any], source_id: str) -> None:
            if not prefix or not params.get("path"):
                return
            relative = Path(params["path"])
            base = root_path.parent
            path = (current_path.parent / relative).resolve()
            if relative.anchor or not path.is_relative_to(base):
                issues.append(HierarchicalCompileIssue(
                    code="CANONICAL_HIERARCHICAL_TEMPLATE_PATH_OUTSIDE_ROOT",
                    message="child template must resolve within the parent Blueprint directory",
                    root_document_id=root_document_id,
                    instance_path=prefix,
                    definition_document_id=definition_document_id,
                    source_node=source_id,
                ))
                return
            params["path"] = path.relative_to(base).as_posix()

        for resource in current.resources:
            new_id = local_resource_map[str(resource.id)]
            if not add_unique("resource", new_id, used_resource_ids, path=prefix):
                continue
            cloned = copy.deepcopy(resource)
            cloned.id = new_id
            cloned.value = _rewrite_local_resource_refs(
                dict(cloned.value), local_resource_map
            )
            if resource.resource_type == "template_image":
                rebase_template_path(cloned.value, resource.id)
            flat_resources.append(cloned)
            resource_runtime_facts[new_id] = {
                "resource_type": str(resource.resource_type),
                "value": copy.deepcopy(dict(resource.value or {})),
            }
            resource_source_map[new_id] = _provenance(
                root_document_id=root_document_id,
                instance_path=prefix,
                definition_document_id=definition_document_id,
                source_node_id=str(resource.id),
                source_port_id="value",
            )

        for node in current.nodes:
            new_id = _qualify(prefix, node.id)
            if not add_unique("node", new_id, used_node_ids, path=prefix):
                continue
            cloned = copy.deepcopy(node)
            cloned.id = new_id
            cloned.enabled = bool(inherited_enabled and node.enabled)
            cloned.params = _rewrite_local_resource_refs(
                dict(cloned.params), local_resource_map
            )
            if node.spec == "resource.template_image" and not cloned.params.get("resource_id"):
                rebase_template_path(cloned.params, node.id)
            flat_nodes.append(cloned)
            source_map[new_id] = _provenance(
                root_document_id=root_document_id,
                instance_path=prefix,
                definition_document_id=definition_document_id,
                source_node_id=str(node.id),
            )

        for watcher in current.watchers:
            new_id = _qualify(prefix, watcher.id)
            if not add_unique("watcher", new_id, used_watcher_ids, path=prefix):
                continue
            cloned = copy.deepcopy(watcher)
            cloned.id = new_id
            if cloned.watch_node:
                cloned.watch_node = _qualify(prefix, cloned.watch_node)
            if cloned.target_node:
                cloned.target_node = _qualify(prefix, cloned.target_node)
            cloned.enabled = bool(inherited_enabled and watcher.enabled)
            flat_watchers.append(cloned)
            watcher_source_map[new_id] = _provenance(
                root_document_id=root_document_id,
                instance_path=prefix,
                definition_document_id=definition_document_id,
                source_node_id=str(watcher.watch_node or ""),
                source_port_id=str(watcher.id),
            )

        child_prefixes: dict[str, str] = {}
        for instance in current.subblueprint_instances:
            resolved = resolved_instances.get(instance.instance_id)
            if resolved is None:
                continue
            child_prefix = _qualify(prefix, instance.instance_id)
            child_prefixes[instance.instance_id] = child_prefix
            instance_map[child_prefix] = {
                "schema": CANONICAL_HIERARCHICAL_PROVENANCE_SCHEMA,
                "root_document_id": root_document_id,
                "instance_path": child_prefix,
                "definition_document_id": str(
                    resolved.interface.definition_document_id
                ),
                "definition_ref": str(instance.definition_ref),
                "interface_revision_or_hash": str(
                    resolved.interface.revision_or_hash
                ),
            }
            visit(
                resolved.definition,
                resolved.definition_path,
                child_prefix,
                inherited_enabled=bool(inherited_enabled and instance.enabled),
                depth=depth + 1,
                definition_document_id=str(
                    resolved.interface.definition_document_id
                ),
            )

            incoming_ports = {
                (edge.dst_node, edge.dst_port)
                for edge in current.edges
                if edge.dst_node == instance.instance_id
            }
            bindings = _binding_map(resolved)
            for port_id, port in _input_port_map(resolved).items():
                if (instance.instance_id, port_id) in incoming_ports:
                    continue
                binding = bindings.get(port_id)
                if binding is None:
                    continue
                value_source = ""
                value: Any = None
                if port.edge_kind == "data" and port_id in instance.parameter_overrides:
                    value = copy.deepcopy(instance.parameter_overrides[port_id])
                    value_source = "parameter_override"
                elif port.edge_kind == "resource" and port_id in instance.resource_overrides:
                    value = copy.deepcopy(instance.resource_overrides[port_id])
                    value_source = "resource_override"
                elif port.edge_kind == "data" and port.default is not None:
                    value = copy.deepcopy(port.default)
                    value_source = "interface_default"
                if not value_source:
                    continue
                overrides.append(
                    RuntimeOverrideInstruction(
                        instance_path=child_prefix,
                        flat_node_id=_qualify(
                            child_prefix, binding.internal_node_id
                        ),
                        internal_port_id=str(binding.internal_port_id),
                        edge_kind=str(port.edge_kind),
                        port_type=str(port.port_type),
                        value=value,
                        source=value_source,
                        local_resource_ids=tuple(local_resource_map),
                        resource_prefix=prefix,
                        local_resource_map=tuple(local_resource_map.items()),
                    )
                )

        def map_endpoint(node_id: str, port_id: str) -> tuple[str, str]:
            if node_id not in resolved_instances:
                return _qualify(prefix, node_id), port_id
            resolved = resolved_instances[node_id]
            binding = _binding_map(resolved).get(port_id)
            if binding is None:
                issues.append(
                    HierarchicalCompileIssue(
                        code="CANONICAL_HIERARCHICAL_INTERFACE_BINDING_MISSING",
                        message=(
                            "instance interface endpoint has no exact internal binding"
                        ),
                        root_document_id=root_document_id,
                        instance_path=child_prefixes.get(node_id, node_id),
                        definition_document_id=definition_document_id,
                        source_node=node_id,
                        source_port=port_id,
                    )
                )
                return "", port_id
            return (
                _qualify(
                    child_prefixes[node_id], binding.internal_node_id
                ),
                str(binding.internal_port_id),
            )

        for edge in current.edges:
            src_node, src_port = map_endpoint(edge.src_node, edge.src_port)
            dst_node, dst_port = map_endpoint(edge.dst_node, edge.dst_port)
            if not src_node or not dst_node:
                continue
            new_id = _qualify(prefix, edge.id)
            if not add_unique("edge", new_id, used_edge_ids, path=prefix):
                continue
            cloned = copy.deepcopy(edge)
            cloned.id = new_id
            cloned.src_node = src_node
            cloned.src_port = src_port
            cloned.dst_node = dst_node
            cloned.dst_port = dst_port
            cloned.enabled = bool(inherited_enabled and edge.enabled)
            flat_edges.append(cloned)
            edge_source_map[new_id] = {
                **_provenance(
                    root_document_id=root_document_id,
                    instance_path=prefix,
                    definition_document_id=definition_document_id,
                    source_node_id=str(edge.src_node),
                    source_port_id=str(edge.src_port),
                    source_edge_id=str(edge.id),
                ),
                "source_dst_node_id": str(edge.dst_node),
                "source_dst_port_id": str(edge.dst_port),
                "runtime_src_node_id": str(src_node),
                "runtime_src_port_id": str(src_port),
                "runtime_dst_node_id": str(dst_node),
                "runtime_dst_port_id": str(dst_port),
            }

        if current.entry_node in resolved_instances:
            resolved = resolved_instances[current.entry_node]
            exec_inputs = [
                port
                for port in resolved.interface.ports
                if port.direction == "input" and port.edge_kind == "exec"
            ]
            if len(exec_inputs) != 1:
                issues.append(
                    HierarchicalCompileIssue(
                        code="CANONICAL_HIERARCHICAL_ENTRY_EXEC_PORT_AMBIGUOUS",
                        message=(
                            "an instance used as project.entry_node must expose exactly "
                            "one exec input interface port"
                        ),
                        root_document_id=root_document_id,
                        instance_path=child_prefixes.get(
                            current.entry_node, current.entry_node
                        ),
                        definition_document_id=definition_document_id,
                        source_node=current.entry_node,
                    )
                )
                return ""
            binding = _binding_map(resolved).get(exec_inputs[0].interface_port_id)
            if binding is None:
                issues.append(
                    HierarchicalCompileIssue(
                        code="CANONICAL_HIERARCHICAL_ENTRY_BINDING_MISSING",
                        message="entry exec interface port has no internal binding",
                        root_document_id=root_document_id,
                        instance_path=child_prefixes.get(
                            current.entry_node, current.entry_node
                        ),
                        definition_document_id=definition_document_id,
                        source_node=current.entry_node,
                        source_port=exec_inputs[0].interface_port_id if exec_inputs else "",
                    )
                )
                return ""
            return _qualify(
                child_prefixes[current.entry_node], binding.internal_node_id
            )
        return _qualify(prefix, current.entry_node)

    root_definition_id = (
        str(project.blueprint_interface.definition_document_id)
        if project.blueprint_interface is not None
        else root_document_id
    )
    entry_node = visit(
        project,
        root_path,
        "",
        inherited_enabled=True,
        depth=0,
        definition_document_id=root_definition_id,
    )

    # Resource outer IDs are namespaced per instance, but typed domain IDs are
    # registry identities whose effective scope is the entire recursively
    # flattened product.  Canonicalize byte-equivalent facts before the flat
    # Blueprint validator or any registry sees them.  Conflicting facts remain
    # fail-closed with both definition/instance provenances.
    if not issues:
        resource_composition = canonicalize_typed_resource_composition(
            flat_resources,
            provenance_by_outer_id=resource_source_map,
            runtime_facts_by_outer_id=resource_runtime_facts,
        )
        for item in resource_composition.issues:
            second = dict(item.second_provenance or {})
            issues.append(
                HierarchicalCompileIssue(
                    code=item.code,
                    message=item.message,
                    root_document_id=root_document_id,
                    instance_path=str(second.get("instance_path", "") or ""),
                    definition_document_id=str(
                        second.get("definition_document_id", "") or ""
                    ),
                    source_node=item.second_outer_id,
                    source_port=item.domain_identity,
                )
            )

        if not resource_composition.issues:
            alias_map = dict(resource_composition.outer_alias_map)
            flat_resources = [copy.deepcopy(item) for item in resource_composition.resources]
            for resource in flat_resources:
                resource.value = _rewrite_local_resource_refs(
                    dict(resource.value or {}), alias_map
                )
            for node in flat_nodes:
                node.params = _rewrite_local_resource_refs(
                    dict(node.params or {}), alias_map
                )

            canonical_source_map: dict[str, dict[str, str]] = {}
            for resource in flat_resources:
                resource_id = str(resource.id)
                source = dict(resource_source_map.get(resource_id, {}) or {})
                equivalents = resource_composition.equivalent_sources.get(
                    resource_id, ()
                )
                instance_paths = sorted(
                    {
                        str(item.get("instance_path", "") or "")
                        for item in equivalents
                        if str(item.get("instance_path", "") or "")
                    }
                )
                definition_ids = sorted(
                    {
                        str(item.get("definition_document_id", "") or "")
                        for item in equivalents
                        if str(item.get("definition_document_id", "") or "")
                    }
                )
                if len(instance_paths) > 1:
                    source["equivalent_instance_paths"] = ",".join(instance_paths)
                if len(definition_ids) > 1:
                    source["equivalent_definition_document_ids"] = ",".join(
                        definition_ids
                    )
                canonical_source_map[resource_id] = source
            resource_source_map = canonical_source_map

            updated_overrides: list[RuntimeOverrideInstruction] = []
            for instruction in overrides:
                resolved_pairs = tuple(
                    (local_id, alias_map.get(flat_id, flat_id))
                    for local_id, flat_id in instruction.local_resource_map
                )
                updated_overrides.append(
                    replace(instruction, local_resource_map=resolved_pairs)
                )
            overrides = updated_overrides

    recognition_miss_edges = []
    retry_imports = [record for record in project.project_capability_imports
                     if record.enabled and RECOVERY_ENTRY in record.metadata]
    if retry_imports:
        nodes = {node.id: node for node in flat_nodes}
        failure_targets = {}
        for edge in flat_edges:
            if edge.enabled and edge.kind == "exec" and edge.src_port == "failure":
                failure_targets.setdefault(edge.src_node, edge.dst_node)
        budget = project.settings.get(RECOVERY_BUDGET)
        for record in retry_imports:
            entry = record.metadata[RECOVERY_ENTRY]
            target = nodes.get(entry) if isinstance(entry, str) else None
            if (RECOVERY_CLOSURE not in record.metadata or type(budget) is not int or not 1 <= budget <= 5
                    or target is None or not target.enabled
                    or target.spec != "variable.get" or target.params.get("name") != RECOVERY_COUNTER
                    or source_map[entry]["instance_path"]):
                issues.append(HierarchicalCompileIssue(
                    "COMPOSED_RECOVERY_ENTRY_INVALID",
                    "recognition retry requires a parent recovery counter entry and a run budget from 1 to 5",
                    root_document_id=root_document_id, instance_path=record.instance_id,
                ))
                continue
            for node in flat_nodes:
                if (not node.enabled or node.spec not in RECOVERABLE_RECOGNITION_SPECS
                        or source_map[node.id]["instance_path"].partition("/")[0] != record.instance_id):
                    continue
                failed_at = failure_targets.get(node.id)
                if failed_at is not None and nodes[failed_at].spec != "core.fail":
                    continue  # The immutable child already handles this outcome.
                edge_id = _qualify(node.id, RECOVERY_PORT)
                if add_unique("edge", edge_id, used_edge_ids, path=record.instance_id):
                    recognition_miss_edges.append(BlueprintV2Edge(
                        edge_id, "exec", node.id, RECOVERY_PORT, entry, "exec_in",
                    ))

    if issues:
        raise HierarchicalCompileError(issues)

    flattened = BlueprintV2Project(
        name=project.name,
        entry_node=entry_node,
        nodes=flat_nodes,
        edges=flat_edges,
        resources=flat_resources,
        watchers=flat_watchers,
        settings=copy.deepcopy(project.settings),
        meta=copy.deepcopy(project.meta),
    )
    flattened.meta.update(
        {
            "canonical_hierarchical_flattening_schema": CANONICAL_HIERARCHICAL_FLATTENING_SCHEMA,
            "canonical_hierarchical_root_project": project.name,
            "canonical_hierarchical_root_document_id": root_document_id,
            "canonical_hierarchical_root_definition_document_id": root_definition_id,
            "canonical_hierarchical_typed_resource_contract": TYPED_RESOURCE_HIERARCHICAL_CONTRACT,
        }
    )
    return FlattenedCanonicalComposition(
        project=flattened,
        root_document_id=root_document_id,
        root_definition_document_id=root_definition_id,
        source_map=source_map,
        edge_source_map=edge_source_map,
        resource_source_map=resource_source_map,
        watcher_source_map=watcher_source_map,
        instance_map=instance_map,
        overrides=overrides,
        recognition_miss_edges=recognition_miss_edges,
        definition_count=len(visited_definitions),
    )


__all__ = [
    "CANONICAL_HIERARCHICAL_FLATTENING_SCHEMA",
    "CANONICAL_HIERARCHICAL_NAMESPACE_SEPARATOR",
    "CANONICAL_HIERARCHICAL_PROVENANCE_SCHEMA",
    "HierarchicalCompileIssue",
    "HierarchicalCompileError",
    "RuntimeOverrideInstruction",
    "FlattenedCanonicalComposition",
    "flatten_canonical_subblueprint_composition",
]
