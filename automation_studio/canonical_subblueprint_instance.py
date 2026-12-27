from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from automation_studio.blueprint_v2.models import (
    CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT,
    CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
    SubBlueprintInstance,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.canonical_blueprint_interface import (
    validate_canonical_blueprint_interface,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.port_compatibility import port_type_compatible
from automation_studio.nodes.specs import PortSpec

CANONICAL_SUBBLUEPRINT_INSTANCE_VALIDATION_SCHEMA = (
    "canonical_subblueprint_instance_validation_v0_1"
)
CANONICAL_SUBBLUEPRINT_INSTANCE_MAX_DEPTH = 32

_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


@dataclass(frozen=True)
class CanonicalSubBlueprintInstanceIssue:
    code: str
    message: str
    instance_id: str = ""
    definition_ref: str = ""
    definition_path: str = ""
    edge_id: str = ""
    port_id: str = ""

    def format(self) -> str:
        context: list[str] = []
        if self.instance_id:
            context.append(f"instance={self.instance_id}")
        if self.definition_ref:
            context.append(f"definition_ref={self.definition_ref}")
        if self.definition_path:
            context.append(f"definition_path={self.definition_path}")
        if self.edge_id:
            context.append(f"edge={self.edge_id}")
        if self.port_id:
            context.append(f"port={self.port_id}")
        suffix = f" ({', '.join(context)})" if context else ""
        return f"{self.code}{suffix}: {self.message}"


@dataclass(frozen=True)
class ResolvedCanonicalSubBlueprintInstance:
    instance: SubBlueprintInstance
    definition_path: Path
    definition: BlueprintV2Project
    interface: BlueprintInterfaceDefinition

    @property
    def ports_by_id(self) -> dict[str, BlueprintInterfacePort]:
        return {
            str(port.interface_port_id): port
            for port in self.interface.ports
            if str(port.interface_port_id)
        }


@dataclass
class CanonicalSubBlueprintInstanceValidationReport:
    schema: str = CANONICAL_SUBBLUEPRINT_INSTANCE_VALIDATION_SCHEMA
    issues: list[CanonicalSubBlueprintInstanceIssue] = field(default_factory=list)
    resolved: dict[str, ResolvedCanonicalSubBlueprintInstance] = field(
        default_factory=dict
    )

    @property
    def ok(self) -> bool:
        return not self.issues

    def error(
        self,
        code: str,
        message: str,
        *,
        instance_id: str = "",
        definition_ref: str = "",
        definition_path: str = "",
        edge_id: str = "",
        port_id: str = "",
    ) -> None:
        self.issues.append(
            CanonicalSubBlueprintInstanceIssue(
                code=code,
                message=message,
                instance_id=instance_id,
                definition_ref=definition_ref,
                definition_path=definition_path,
                edge_id=edge_id,
                port_id=port_id,
            )
        )


def _find_port(ports: Iterable[PortSpec], port_id: str) -> PortSpec | None:
    return next((port for port in ports if port.name == port_id), None)


def _resolve_reference_path(
    project: BlueprintV2Project,
    project_path: Path,
    instance: SubBlueprintInstance,
    report: CanonicalSubBlueprintInstanceValidationReport,
) -> Path | None:
    ref_id = str(instance.definition_ref or "").strip()
    refs = {str(ref.id or "").strip(): ref for ref in project.subblueprints}
    ref = refs.get(ref_id)
    if ref is None:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_REF_UNKNOWN",
            "definition_ref does not name a declared subblueprint reference",
            instance_id=instance.instance_id,
            definition_ref=ref_id,
        )
        return None
    if not ref.enabled:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_REF_DISABLED",
            "definition_ref points to a disabled subblueprint reference",
            instance_id=instance.instance_id,
            definition_ref=ref_id,
        )
        return None
    declared = str(ref.path or "").replace("\\", "/")
    return (project_path.parent / declared).resolve(strict=False)


def _validate_local_instance_shape(
    project: BlueprintV2Project,
    report: CanonicalSubBlueprintInstanceValidationReport,
) -> None:
    ordinary_node_ids = {str(node.id) for node in project.nodes}
    seen_instance_ids: set[str] = set()
    for instance in project.subblueprint_instances:
        instance_id = str(instance.instance_id or "").strip()
        definition_ref = str(instance.definition_ref or "").strip()
        document_id = str(instance.resolved_definition_document_id or "").strip()
        revision = str(instance.pinned_interface_revision_or_hash or "").strip()

        if instance.contract != CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT_UNSUPPORTED",
                (
                    f"contract must be {CANONICAL_SUBBLUEPRINT_INSTANCE_CONTRACT!r}, "
                    f"got {instance.contract!r}"
                ),
                instance_id=instance_id,
                definition_ref=definition_ref,
            )
        if instance.version != CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION_UNSUPPORTED",
                (
                    f"version must be {CANONICAL_SUBBLUEPRINT_INSTANCE_VERSION}, "
                    f"got {instance.version!r}"
                ),
                instance_id=instance_id,
                definition_ref=definition_ref,
            )

        if not instance_id:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_ID_MISSING",
                "instance_id is empty",
                definition_ref=definition_ref,
            )
        elif not _STABLE_ID_RE.fullmatch(instance_id):
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_ID_INVALID",
                f"instance_id must be a stable identifier, got {instance_id!r}",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )
        if instance_id in seen_instance_ids:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_ID_DUPLICATE",
                "instance_id must be unique within the parent Blueprint",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )
        seen_instance_ids.add(instance_id)
        if instance_id in ordinary_node_ids:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_NODE_ID_COLLISION",
                "instance_id collides with an ordinary Blueprint node id",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )

        if not definition_ref:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_REF_MISSING",
                "definition_ref is empty",
                instance_id=instance_id,
            )
        elif not _STABLE_ID_RE.fullmatch(definition_ref):
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_REF_INVALID",
                f"definition_ref must be a stable identifier, got {definition_ref!r}",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )

        if not document_id:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_DOCUMENT_ID_MISSING",
                "resolved_definition_document_id is empty",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )
        elif not _STABLE_ID_RE.fullmatch(document_id):
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_DOCUMENT_ID_INVALID",
                (
                    "resolved_definition_document_id must be a stable identifier, "
                    f"got {document_id!r}"
                ),
                instance_id=instance_id,
                definition_ref=definition_ref,
            )
        if not revision:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_INTERFACE_PIN_MISSING",
                "pinned_interface_revision_or_hash is empty",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )

        snapshot = instance.pinned_interface_snapshot
        if snapshot is not None:
            if str(snapshot.definition_document_id or "").strip() != document_id:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_PIN_SNAPSHOT_DOCUMENT_ID_MISMATCH",
                    "pinned_interface_snapshot.definition_document_id must match the instance pin",
                    instance_id=instance_id,
                    definition_ref=definition_ref,
                )
            if str(snapshot.revision_or_hash or "").strip() != revision:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_PIN_SNAPSHOT_REVISION_MISMATCH",
                    "pinned_interface_snapshot.revision_or_hash must match the instance pin",
                    instance_id=instance_id,
                    definition_ref=definition_ref,
                )

        if not math.isfinite(float(instance.position.x)) or not math.isfinite(
            float(instance.position.y)
        ):
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_POSITION_INVALID",
                "position must contain finite x/y coordinates",
                instance_id=instance_id,
                definition_ref=definition_ref,
            )


def _load_and_validate_definition(
    project: BlueprintV2Project,
    project_path: Path,
    instance: SubBlueprintInstance,
    registry: NodeRegistry,
    report: CanonicalSubBlueprintInstanceValidationReport,
) -> ResolvedCanonicalSubBlueprintInstance | None:
    definition_path = _resolve_reference_path(project, project_path, instance, report)
    if definition_path is None:
        return None
    if not definition_path.exists():
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_FILE_MISSING",
            "referenced child Blueprint file does not exist",
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
        )
        return None
    try:
        child = load_blueprint_v2(definition_path)
    except Exception as exc:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_DEFINITION_LOAD_FAILED",
            f"cannot load child Blueprint: {type(exc).__name__}: {exc}",
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
        )
        return None

    interface = child.blueprint_interface
    if interface is None:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_INTERFACE_MISSING",
            "child Blueprint has no canonical blueprint_interface",
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
        )
        return None

    interface_report = validate_canonical_blueprint_interface(child, registry)
    for issue in interface_report.issues:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_CHILD_INTERFACE_INVALID",
            issue.format(),
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
            port_id=issue.interface_port_id,
        )

    expected_document_id = str(instance.resolved_definition_document_id or "").strip()
    if str(interface.definition_document_id or "").strip() != expected_document_id:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_DOCUMENT_ID_MISMATCH",
            (
                "resolved_definition_document_id does not match the child canonical "
                f"interface: expected {expected_document_id!r}, got "
                f"{interface.definition_document_id!r}"
            ),
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
        )

    expected_revision = str(instance.pinned_interface_revision_or_hash or "").strip()
    if str(interface.revision_or_hash or "").strip() != expected_revision:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_INTERFACE_PIN_MISMATCH",
            (
                "pinned_interface_revision_or_hash does not match the child canonical "
                f"interface: expected {expected_revision!r}, got "
                f"{interface.revision_or_hash!r}"
            ),
            instance_id=instance.instance_id,
            definition_ref=instance.definition_ref,
            definition_path=str(definition_path),
        )

    resolved = ResolvedCanonicalSubBlueprintInstance(
        instance=instance,
        definition_path=definition_path,
        definition=child,
        interface=interface,
    )
    return resolved


def _ordinary_endpoint_port(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    node_id: str,
    port_id: str,
    *,
    direction: str,
) -> PortSpec | None:
    node = project.node_map().get(node_id)
    if node is None or not registry.has(node.spec):
        return None
    spec = registry.get(node.spec)
    ports = spec.outputs if direction == "output" else spec.inputs
    return _find_port(ports, port_id)


def _validate_instance_edges_and_overrides(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    report: CanonicalSubBlueprintInstanceValidationReport,
) -> None:
    instances = report.resolved
    if not instances:
        return

    incoming: dict[tuple[str, str], list[str]] = {}
    for edge in project.edges:
        src_instance = instances.get(edge.src_node)
        dst_instance = instances.get(edge.dst_node)
        if src_instance is None and dst_instance is None:
            continue

        src_port_type = ""
        src_type_policy = "strict"
        dst_port_type = ""

        if src_instance is not None:
            port = src_instance.ports_by_id.get(edge.src_port)
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_SOURCE_PORT_UNKNOWN",
                    "edge source port is not declared by the pinned child interface",
                    instance_id=edge.src_node,
                    edge_id=edge.id,
                    port_id=edge.src_port,
                )
            else:
                if port.direction != "output":
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_SOURCE_DIRECTION_INVALID",
                        "an edge source must use an output interface port",
                        instance_id=edge.src_node,
                        edge_id=edge.id,
                        port_id=edge.src_port,
                    )
                if port.edge_kind != edge.kind:
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_SOURCE_EDGE_KIND_MISMATCH",
                        (
                            f"edge kind {edge.kind!r} does not match interface port "
                            f"edge_kind {port.edge_kind!r}"
                        ),
                        instance_id=edge.src_node,
                        edge_id=edge.id,
                        port_id=edge.src_port,
                    )
                src_port_type = str(port.port_type)
        else:
            port = _ordinary_endpoint_port(
                project,
                registry,
                edge.src_node,
                edge.src_port,
                direction="output",
            )
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_EDGE_SOURCE_INVALID",
                    "edge source node/port is not a declared ordinary output endpoint",
                    edge_id=edge.id,
                    port_id=edge.src_port,
                )
            else:
                if port.layer != edge.kind:
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_EDGE_SOURCE_LAYER_MISMATCH",
                        f"edge kind {edge.kind!r} does not match source layer {port.layer!r}",
                        edge_id=edge.id,
                        port_id=edge.src_port,
                    )
                src_port_type = str(port.port_type)
                src_type_policy = str(getattr(port, "type_policy", "strict") or "strict")

        if dst_instance is not None:
            port = dst_instance.ports_by_id.get(edge.dst_port)
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_TARGET_PORT_UNKNOWN",
                    "edge target port is not declared by the pinned child interface",
                    instance_id=edge.dst_node,
                    edge_id=edge.id,
                    port_id=edge.dst_port,
                )
            else:
                if port.direction != "input":
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_TARGET_DIRECTION_INVALID",
                        "an edge target must use an input interface port",
                        instance_id=edge.dst_node,
                        edge_id=edge.id,
                        port_id=edge.dst_port,
                    )
                if port.edge_kind != edge.kind:
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_TARGET_EDGE_KIND_MISMATCH",
                        (
                            f"edge kind {edge.kind!r} does not match interface port "
                            f"edge_kind {port.edge_kind!r}"
                        ),
                        instance_id=edge.dst_node,
                        edge_id=edge.id,
                        port_id=edge.dst_port,
                    )
                dst_port_type = str(port.port_type)
                incoming.setdefault((edge.dst_node, edge.dst_port), []).append(edge.id)
        else:
            port = _ordinary_endpoint_port(
                project,
                registry,
                edge.dst_node,
                edge.dst_port,
                direction="input",
            )
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_EDGE_TARGET_INVALID",
                    "edge target node/port is not a declared ordinary input endpoint",
                    edge_id=edge.id,
                    port_id=edge.dst_port,
                )
            else:
                if port.layer != edge.kind:
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_INSTANCE_EDGE_TARGET_LAYER_MISMATCH",
                        f"edge kind {edge.kind!r} does not match target layer {port.layer!r}",
                        edge_id=edge.id,
                        port_id=edge.dst_port,
                    )
                dst_port_type = str(port.port_type)

        if (
            src_port_type
            and dst_port_type
            and not port_type_compatible(src_port_type, dst_port_type, source_policy=src_type_policy)
        ):
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_EDGE_PORT_TYPE_MISMATCH",
                (
                    f"edge source port_type {src_port_type!r} does not match target "
                    f"port_type {dst_port_type!r}"
                ),
                edge_id=edge.id,
            )

    for instance_id, resolved in instances.items():
        ports = resolved.ports_by_id
        parameter_overrides = {
            str(key): value
            for key, value in resolved.instance.parameter_overrides.items()
        }
        resource_overrides = {
            str(key): value
            for key, value in resolved.instance.resource_overrides.items()
        }

        for port_id in parameter_overrides:
            port = ports.get(port_id)
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_PARAMETER_OVERRIDE_PORT_UNKNOWN",
                    "parameter_overrides references an unknown interface port",
                    instance_id=instance_id,
                    port_id=port_id,
                )
            elif port.direction != "input" or port.edge_kind != "data":
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_PARAMETER_OVERRIDE_KIND_INVALID",
                    "parameter_overrides may target data input ports only",
                    instance_id=instance_id,
                    port_id=port_id,
                )

        for port_id in resource_overrides:
            port = ports.get(port_id)
            if port is None:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_RESOURCE_OVERRIDE_PORT_UNKNOWN",
                    "resource_overrides references an unknown interface port",
                    instance_id=instance_id,
                    port_id=port_id,
                )
            elif port.direction != "input" or port.edge_kind != "resource":
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_RESOURCE_OVERRIDE_KIND_INVALID",
                    "resource_overrides may target resource input ports only",
                    instance_id=instance_id,
                    port_id=port_id,
                )

        entry_exec_ports = [
            item
            for item in ports.values()
            if item.direction == "input" and item.edge_kind == "exec"
        ]
        for port_id, port in ports.items():
            if port.direction != "input":
                continue
            edge_ids = incoming.get((instance_id, port_id), [])
            accepts_multiple_control_predecessors = str(port.edge_kind) == "exec"
            if len(edge_ids) > 1 and not (bool(port.multiple) or accepts_multiple_control_predecessors):
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_INPUT_MULTIPLE_REQUIRES_DECLARATION",
                    "multiple incoming value/resource edges require a canonical input declared multiple=True",
                    instance_id=instance_id,
                    port_id=port_id,
                )
            has_parameter_override = port_id in parameter_overrides
            has_resource_override = port_id in resource_overrides
            if edge_ids and (has_parameter_override or has_resource_override):
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_INPUT_EDGE_OVERRIDE_CONFLICT",
                    "an instance input cannot be supplied by both an edge and an override",
                    instance_id=instance_id,
                    port_id=port_id,
                )
            entry_supplied = (
                project.entry_node == instance_id
                and port.edge_kind == "exec"
                and len(entry_exec_ports) == 1
            )
            supplied = bool(
                edge_ids
                or has_parameter_override
                or has_resource_override
                or entry_supplied
            )
            if (
                resolved.instance.enabled
                and port.required
                and port.default is None
                and not supplied
            ):
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_REQUIRED_INPUT_UNBOUND",
                    "required child interface input has no parent edge or legal override",
                    instance_id=instance_id,
                    port_id=port_id,
                )


def _validate_recursive_references(
    root_project: BlueprintV2Project,
    root_path: Path,
    registry: NodeRegistry,
    report: CanonicalSubBlueprintInstanceValidationReport,
    *,
    max_depth: int,
) -> None:
    visited: set[Path] = set()
    definitions: dict[str, Path] = {}

    def visit(
        project: BlueprintV2Project,
        path: Path,
        stack: tuple[Path, ...],
        *,
        is_root: bool,
    ) -> None:
        normalized = path.resolve(strict=False)
        if len(stack) > max_depth:
            report.error(
                "CANONICAL_SUBBLUEPRINT_INSTANCE_MAX_DEPTH_EXCEEDED",
                f"canonical instance definition depth exceeds max_depth={max_depth}",
                definition_path=str(normalized),
            )
            return
        if normalized in visited:
            return
        visited.add(normalized)
        interface = project.blueprint_interface
        if interface is not None:
            identity = str(interface.definition_document_id or "")
            previous = definitions.get(identity)
            if previous is not None and previous != normalized:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_DUPLICATE_DEFINITION_IDENTITY",
                    "different saved files claim the same definition_document_id",
                    definition_path=str(normalized),
                )
            definitions[identity] = normalized

        if is_root:
            resolved_by_id = report.resolved
        else:
            local = CanonicalSubBlueprintInstanceValidationReport()
            _validate_local_instance_shape(project, local)
            for nested_instance in project.subblueprint_instances:
                nested_resolved = _load_and_validate_definition(
                    project, normalized, nested_instance, registry, local
                )
                if (
                    nested_resolved is not None
                    and nested_instance.instance_id not in local.resolved
                ):
                    local.resolved[nested_instance.instance_id] = nested_resolved
            _validate_instance_edges_and_overrides(project, registry, local)
            report.issues.extend(local.issues)
            resolved_by_id = local.resolved

        for instance in project.subblueprint_instances:
            resolved = resolved_by_id.get(instance.instance_id)
            if resolved is None:
                continue
            child_path = resolved.definition_path.resolve(strict=False)
            if child_path in stack or child_path == normalized:
                cycle = list(stack) + [normalized, child_path]
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_RECURSIVE_REFERENCE",
                    " -> ".join(item.name for item in cycle),
                    instance_id=instance.instance_id,
                    definition_ref=instance.definition_ref,
                    definition_path=str(child_path),
                )
                continue
            visit(
                resolved.definition,
                child_path,
                stack + (normalized,),
                is_root=False,
            )

    visit(root_project, root_path, (), is_root=True)


def validate_canonical_subblueprint_instances(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None = None,
    max_depth: int = CANONICAL_SUBBLUEPRINT_INSTANCE_MAX_DEPTH,
) -> CanonicalSubBlueprintInstanceValidationReport:
    report = CanonicalSubBlueprintInstanceValidationReport()
    _validate_local_instance_shape(project, report)
    if not project.subblueprint_instances:
        return report

    if source_path is None:
        report.error(
            "CANONICAL_SUBBLUEPRINT_INSTANCE_SOURCE_PATH_REQUIRED",
            "a saved parent Blueprint path is required to resolve child definitions",
        )
        return report

    parent_path = Path(source_path).resolve(strict=False)
    for instance in project.subblueprint_instances:
        resolved = _load_and_validate_definition(
            project, parent_path, instance, registry, report
        )
        if resolved is not None and instance.instance_id not in report.resolved:
            report.resolved[instance.instance_id] = resolved

    _validate_instance_edges_and_overrides(project, registry, report)
    _validate_recursive_references(
        project,
        parent_path,
        registry,
        report,
        max_depth=max(1, int(max_depth)),
    )
    return report


__all__ = [
    "CANONICAL_SUBBLUEPRINT_INSTANCE_VALIDATION_SCHEMA",
    "CANONICAL_SUBBLUEPRINT_INSTANCE_MAX_DEPTH",
    "CanonicalSubBlueprintInstanceIssue",
    "ResolvedCanonicalSubBlueprintInstance",
    "CanonicalSubBlueprintInstanceValidationReport",
    "validate_canonical_subblueprint_instances",
]
