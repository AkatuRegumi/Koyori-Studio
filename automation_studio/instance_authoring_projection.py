from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
    SubBlueprintInstance,
)
from automation_studio.canonical_subblueprint_instance import (
    ResolvedCanonicalSubBlueprintInstance,
    validate_canonical_subblueprint_instances,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import PortSpec
from automation_studio.hierarchical_authoring_compile import (
    BlueprintAuthoringRevision,
    normalize_blueprint_path,
)
from automation_studio.project_module_authoring import (
    ProjectModuleInstanceProjection,
    project_module_instance_projections,
)


@dataclass(frozen=True)
class CanonicalInstanceAuthoringProjection:
    """Read-only GraphCanvas projection of one canonical SubBlueprintInstance.

    The instance remains the persisted structural identity.  This projection only
    resolves its pinned child interface and optional ProjectModule styling metadata;
    it does not own nodes, edges, runtime semantics or a second layout truth.
    """

    instance: SubBlueprintInstance
    definition_path: Path | None
    definition_document_id: str
    interface_id: str
    interface_revision_or_hash: str
    definition: BlueprintV2Project | None
    interface: BlueprintInterfaceDefinition | None
    input_ports: tuple[PortSpec, ...]
    output_ports: tuple[PortSpec, ...]
    module: ProjectModuleInstanceProjection | None = None
    issues: tuple[str, ...] = ()
    authoring_warnings: tuple[str, ...] = ()
    interface_stale: bool = False
    saved_definition: BlueprintV2Project | None = None

    @property
    def instance_id(self) -> str:
        return str(self.instance.instance_id or "")

    @property
    def display_name(self) -> str:
        if self.module is not None:
            candidate = str(self.module.display_name or self.module.editor_label or "").strip()
            if candidate:
                return candidate
        metadata = dict(self.instance.semantic_role_metadata or {})
        for key in ("display_name", "label", "title", "semantic_role"):
            candidate = str(metadata.get(key, "") or "").strip()
            if candidate:
                return candidate
        return self.instance_id

    @property
    def semantic_role(self) -> str:
        if self.module is not None:
            return str(self.module.module_kind or self.module.module_id or "").strip()
        metadata = dict(self.instance.semantic_role_metadata or {})
        return str(metadata.get("semantic_role", "") or metadata.get("role", "") or "").strip()

    @property
    def color_token(self) -> str:
        if self.module is not None:
            return str(self.module.color_token or "").strip()
        return str(dict(self.instance.semantic_role_metadata or {}).get("color_token", "") or "").strip()

    @property
    def resolved(self) -> bool:
        return self.definition_path is not None and not self.issues

    def port(self, port_name: str, direction: str) -> PortSpec | None:
        ports = self.output_ports if direction == "output" else self.input_ports
        return next((port for port in ports if port.name == port_name), None)


def _find_internal_port_role(
    resolved: ResolvedCanonicalSubBlueprintInstance,
    interface_port: BlueprintInterfacePort,
    bindings_by_id: dict[str, BlueprintInterfaceBinding],
    registry: NodeRegistry,
) -> tuple[str, str]:
    binding = bindings_by_id.get(str(interface_port.interface_port_id or ""))
    if binding is None:
        return "connectable", "strict"
    node = next(
        (
            candidate
            for candidate in resolved.definition.nodes
            if str(candidate.id) == str(binding.internal_node_id)
        ),
        None,
    )
    if node is None or not registry.has(str(node.spec)):
        return "connectable", "strict"
    spec = registry.get(str(node.spec))
    ports: Iterable[PortSpec]
    if str(interface_port.direction) == "output":
        ports = spec.outputs
    else:
        ports = spec.inputs
    internal = next(
        (port for port in ports if str(port.name) == str(binding.internal_port_id)),
        None,
    )
    if internal is None:
        return "connectable", "strict"
    return (
        str(getattr(internal, "authoring_role", "connectable") or "connectable"),
        str(getattr(internal, "type_policy", "strict") or "strict"),
    )


def _project_interface_ports(
    resolved: ResolvedCanonicalSubBlueprintInstance,
    registry: NodeRegistry,
    *,
    interface: BlueprintInterfaceDefinition | None = None,
) -> tuple[tuple[PortSpec, ...], tuple[PortSpec, ...]]:
    source_interface = interface or resolved.interface
    bindings_by_id = {
        str(binding.interface_port_id): binding
        for binding in source_interface.bindings
        if str(binding.interface_port_id)
    }
    inputs: list[PortSpec] = []
    outputs: list[PortSpec] = []
    for interface_port in source_interface.ports:
        role, type_policy = _find_internal_port_role(
            resolved,
            interface_port,
            bindings_by_id,
            registry,
        )
        projected = PortSpec(
            name=str(interface_port.interface_port_id or ""),
            label=str(interface_port.display_name or interface_port.interface_port_id or ""),
            port_type=str(interface_port.port_type or "any"),
            direction=("output" if str(interface_port.direction) == "output" else "input"),
            layer=str(interface_port.edge_kind or "data"),
            required=bool(interface_port.required),
            multiple=bool(interface_port.multiple),
            description=str(interface_port.description or ""),
            authoring_role=role,
            type_policy=type_policy,
        )
        if not projected.authoring_visible:
            continue
        if projected.direction == "output":
            outputs.append(projected)
        else:
            inputs.append(projected)
    return tuple(inputs), tuple(outputs)


_AUTHORING_STALE_ISSUE_CODES = {
    "CANONICAL_SUBBLUEPRINT_INSTANCE_INTERFACE_PIN_MISMATCH",
    "CANONICAL_SUBBLUEPRINT_INSTANCE_DOCUMENT_ID_MISMATCH",
}


def project_canonical_instances_for_authoring(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None,
    definition_overrides: Mapping[str, BlueprintV2Project] | None = None,
    previous_projections: Mapping[str, CanonicalInstanceAuthoringProjection] | None = None,
) -> dict[str, CanonicalInstanceAuthoringProjection]:
    """Resolve all instance boundary ports for the existing single GraphCanvas.

    Invalid instances remain visible as unresolved composite objects, while all
    structural validation stays owned by the canonical validation/compiler path.
    """

    report = validate_canonical_subblueprint_instances(
        project,
        registry,
        source_path=source_path,
    )
    overrides = {
        normalize_blueprint_path(path): value
        for path, value in dict(definition_overrides or {}).items()
    }
    previous = dict(previous_projections or {})
    modules = {
        str(item.blueprint_instance_id): item
        for item in project_module_instance_projections(project)
    }
    issues_by_instance: dict[str, list[str]] = {}
    stale_by_instance: dict[str, list[str]] = {}
    global_issues: list[str] = []
    global_stale: list[str] = []
    for issue in report.issues:
        text = issue.format()
        instance_id = str(issue.instance_id or "")
        target = (
            stale_by_instance
            if str(issue.code or "") in _AUTHORING_STALE_ISSUE_CODES
            else issues_by_instance
        )
        if instance_id:
            target.setdefault(instance_id, []).append(text)
        elif target is stale_by_instance:
            global_stale.append(text)
        else:
            global_issues.append(text)

    projections: dict[str, CanonicalInstanceAuthoringProjection] = {}
    for instance in project.subblueprint_instances:
        instance_id = str(instance.instance_id or "")
        resolved = report.resolved.get(instance_id)
        local_issues = tuple(issues_by_instance.get(instance_id, ()) or global_issues)
        local_stale = tuple(stale_by_instance.get(instance_id, ()) or global_stale)
        if resolved is None:
            prior = previous.get(instance_id)
            if prior is not None and prior.interface is not None and prior.definition_path is not None:
                override = overrides.get(normalize_blueprint_path(prior.definition_path))
                interface_stale = bool(
                    override is not None
                    and BlueprintAuthoringRevision.capture(override).interface_fingerprint
                    != BlueprintAuthoringRevision.capture(prior.saved_definition or prior.definition or override).interface_fingerprint
                )
                projections[instance_id] = CanonicalInstanceAuthoringProjection(
                    instance=instance,
                    definition_path=prior.definition_path,
                    definition_document_id=prior.definition_document_id,
                    interface_id=prior.interface_id,
                    interface_revision_or_hash=str(instance.pinned_interface_revision_or_hash or prior.interface_revision_or_hash),
                    definition=override or prior.definition,
                    interface=prior.interface,
                    input_ports=prior.input_ports,
                    output_ports=prior.output_ports,
                    module=modules.get(instance_id),
                    issues=(),
                    authoring_warnings=local_issues or ("pinned interface is stale; preserved from the open parent projection",),
                    interface_stale=True if local_issues else interface_stale,
                    saved_definition=prior.saved_definition or prior.definition,
                )
                continue
            projections[instance_id] = CanonicalInstanceAuthoringProjection(
                instance=instance,
                definition_path=None,
                definition_document_id=str(instance.resolved_definition_document_id or ""),
                interface_id="",
                interface_revision_or_hash=str(instance.pinned_interface_revision_or_hash or ""),
                definition=None,
                interface=None,
                input_ports=(),
                output_ports=(),
                module=modules.get(instance_id),
                issues=local_issues or ("canonical child definition is unresolved",),
            )
            continue
        input_ports, output_ports = _project_interface_ports(resolved, registry)
        override = overrides.get(normalize_blueprint_path(resolved.definition_path))
        prior = previous.get(instance_id)
        pinned_snapshot = instance.pinned_interface_snapshot
        pinned_mismatch = bool(local_stale) or bool(
            str(instance.pinned_interface_revision_or_hash or "")
            and str(instance.pinned_interface_revision_or_hash or "")
            != str(resolved.interface.revision_or_hash or "")
        ) or bool(
            str(instance.resolved_definition_document_id or "")
            and str(instance.resolved_definition_document_id or "")
            != str(resolved.interface.definition_document_id or "")
        )
        interface_stale = pinned_mismatch
        warnings: tuple[str, ...] = tuple(local_stale)
        projected_interface = resolved.interface
        projected_inputs = input_ports
        projected_outputs = output_ports
        projected_revision = str(resolved.interface.revision_or_hash or "")
        projected_definition_id = str(resolved.interface.definition_document_id or "")
        saved_definition = resolved.definition
        if pinned_mismatch:
            warnings = warnings + (
                "INTERFACE_STALE: child interface changed; explicit repin is required before new parent authoring connections",
            )
            if prior is not None and prior.interface is not None:
                projected_interface = prior.interface
                projected_inputs = prior.input_ports
                projected_outputs = prior.output_ports
                projected_revision = str(instance.pinned_interface_revision_or_hash or prior.interface_revision_or_hash)
                projected_definition_id = str(instance.resolved_definition_document_id or prior.definition_document_id)
                saved_definition = prior.saved_definition or prior.definition
            elif pinned_snapshot is not None:
                projected_interface = pinned_snapshot
                projected_inputs, projected_outputs = _project_interface_ports(
                    resolved,
                    registry,
                    interface=pinned_snapshot,
                )
                projected_revision = str(pinned_snapshot.revision_or_hash or instance.pinned_interface_revision_or_hash)
                projected_definition_id = str(pinned_snapshot.definition_document_id or instance.resolved_definition_document_id)
            else:
                warnings = warnings + (
                    "LEGACY_PIN_SNAPSHOT_MISSING: current child ports are shown read-only until explicit repin materializes a snapshot",
                )
        if override is not None:
            saved_revision = BlueprintAuthoringRevision.capture(resolved.definition)
            override_revision = BlueprintAuthoringRevision.capture(override)
            if saved_revision.interface_fingerprint != override_revision.interface_fingerprint:
                interface_stale = True
                warnings = warnings + (
                    "INTERFACE_STALE: open child interface differs from the pinned saved interface; boundary ports remain pinned",
                )
                if prior is not None and prior.interface is not None:
                    projected_interface = prior.interface
                    projected_inputs = prior.input_ports
                    projected_outputs = prior.output_ports
                    projected_revision = str(instance.pinned_interface_revision_or_hash or prior.interface_revision_or_hash)
                    projected_definition_id = str(instance.resolved_definition_document_id or prior.definition_document_id)
                    saved_definition = prior.saved_definition or prior.definition
                elif pinned_snapshot is not None:
                    projected_interface = pinned_snapshot
                    projected_inputs, projected_outputs = _project_interface_ports(
                        resolved,
                        registry,
                        interface=pinned_snapshot,
                    )
                    projected_revision = str(pinned_snapshot.revision_or_hash or instance.pinned_interface_revision_or_hash)
                    projected_definition_id = str(pinned_snapshot.definition_document_id or instance.resolved_definition_document_id)
        projections[instance_id] = CanonicalInstanceAuthoringProjection(
            instance=instance,
            definition_path=resolved.definition_path,
            definition_document_id=projected_definition_id,
            interface_id=str(projected_interface.interface_id or ""),
            interface_revision_or_hash=projected_revision,
            definition=override or resolved.definition,
            interface=projected_interface,
            input_ports=projected_inputs,
            output_ports=projected_outputs,
            module=modules.get(instance_id),
            issues=local_issues,
            authoring_warnings=warnings,
            interface_stale=interface_stale,
            saved_definition=saved_definition,
        )
    return projections


def instance_port_spec(
    projections: dict[str, CanonicalInstanceAuthoringProjection],
    instance_id: str,
    port_name: str,
    direction: str,
) -> PortSpec | None:
    projection = projections.get(str(instance_id or ""))
    if projection is None:
        return None
    return projection.port(str(port_name or ""), str(direction or ""))


__all__ = [
    "CanonicalInstanceAuthoringProjection",
    "project_canonical_instances_for_authoring",
    "instance_port_spec",
]
