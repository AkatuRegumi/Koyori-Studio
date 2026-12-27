from __future__ import annotations

"""Canonical Blueprint interface authoring helpers.

This module is deliberately Qt-free.  It edits only the owning
``BlueprintV2Project.blueprint_interface`` and never creates graph nodes,
RuntimePlan objects, Runner paths, or cross-document transactions.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Iterable
from uuid import uuid4

from automation_studio.blueprint_v2.models import (
    CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE,
    CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY,
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
)
from automation_studio.canonical_blueprint_interface import (
    CanonicalBlueprintInterfaceValidationReport,
    validate_canonical_blueprint_interface,
)
from automation_studio.nodes import NodeRegistry, PortSpec

_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


@dataclass(frozen=True, slots=True)
class CanonicalInterfaceEndpoint:
    node_id: str
    node_title: str
    internal_port_id: str
    port_label: str
    direction: str
    edge_kind: str
    port_type: str
    required: bool
    multiple: bool
    authoring_visible: bool

    @property
    def endpoint_id(self) -> str:
        return f"{self.node_id}.{self.internal_port_id}"

    @property
    def display_label(self) -> str:
        title = self.node_title or self.node_id
        label = self.port_label or self.internal_port_id
        multiplicity = "*" if self.multiple else ""
        return f"{title} · {label}{multiplicity}  [{self.edge_kind}:{self.port_type}]"


def _port_specs(spec, direction: str) -> Iterable[PortSpec]:
    return spec.inputs if direction == "input" else spec.outputs


def enumerate_internal_interface_endpoints(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    direction: str | None = None,
) -> tuple[CanonicalInterfaceEndpoint, ...]:
    directions = (direction,) if direction in {"input", "output"} else ("input", "output")
    result: list[CanonicalInterfaceEndpoint] = []
    for node in project.nodes:
        if not registry.has(node.spec):
            continue
        spec = registry.get(node.spec)
        for current_direction in directions:
            for port in _port_specs(spec, current_direction):
                if str(port.layer or "") not in {"exec", "data", "resource"}:
                    continue
                if not bool(getattr(port, "authoring_visible", True)):
                    continue
                result.append(
                    CanonicalInterfaceEndpoint(
                        node_id=str(node.id),
                        node_title=str(node.title or node.id),
                        internal_port_id=str(port.name),
                        port_label=str(port.label or port.name),
                        direction=current_direction,
                        edge_kind=str(port.layer),
                        port_type=str(port.port_type or "any"),
                        required=bool(port.required),
                        multiple=bool(getattr(port, "multiple", False)),
                        authoring_visible=True,
                    )
                )
    return tuple(
        sorted(
            result,
            key=lambda item: (
                0 if item.direction == "input" else 1,
                item.node_title.casefold(),
                item.node_id.casefold(),
                item.internal_port_id.casefold(),
            ),
        )
    )


def _revision_payload(definition: BlueprintInterfaceDefinition) -> dict[str, object]:
    payload = definition.to_dict()
    payload["revision_or_hash"] = ""
    return payload


def canonical_interface_revision(definition: BlueprintInterfaceDefinition) -> str:
    encoded = json.dumps(
        _revision_payload(definition),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return "sha256:" + sha256(encoded).hexdigest()


def _identity_seed(project: BlueprintV2Project) -> str:
    identity = getattr(project, "project_editing_identity", None)
    project_uid = str(getattr(identity, "project_uid", "") or "").strip()
    if project_uid:
        return project_uid
    return uuid4().hex


def make_empty_canonical_interface(
    project: BlueprintV2Project,
    *,
    interface_id: str = "",
    definition_document_id: str = "",
    description: str = "",
) -> BlueprintInterfaceDefinition:
    seed = _identity_seed(project)
    definition = BlueprintInterfaceDefinition(
        interface_id=str(interface_id or f"interface:{seed}"),
        definition_document_id=str(definition_document_id or f"blueprint:{seed}"),
        revision_or_hash="",
        ports=[],
        bindings=[],
        description=str(description or ""),
    )
    definition.revision_or_hash = canonical_interface_revision(definition)
    return definition


def normalized_canonical_interface_definition(
    definition: BlueprintInterfaceDefinition,
) -> BlueprintInterfaceDefinition:
    normalized = deepcopy(definition)
    normalized.interface_id = str(normalized.interface_id or "").strip()
    normalized.definition_document_id = str(normalized.definition_document_id or "").strip()
    normalized.description = str(normalized.description or "").strip()
    for port in normalized.ports:
        port.interface_port_id = str(port.interface_port_id or "").strip()
        port.display_name = str(port.display_name or port.interface_port_id).strip()
        port.direction = str(port.direction or "").strip()
        port.edge_kind = str(port.edge_kind or "").strip()
        port.port_type = str(port.port_type or "any").strip()
        port.binding_policy = CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY
        port.description = str(port.description or "").strip()
        port.multiple = bool(port.multiple) if port.direction == "input" else False
        if port.direction == "output":
            port.required = False
            port.default = None
    for binding in normalized.bindings:
        binding.interface_port_id = str(binding.interface_port_id or "").strip()
        binding.internal_node_id = str(binding.internal_node_id or "").strip()
        binding.internal_port_id = str(binding.internal_port_id or "").strip()
        binding.binding_mode = CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE
    normalized.revision_or_hash = canonical_interface_revision(normalized)
    return normalized


def validate_canonical_interface_authoring_definition(
    project: BlueprintV2Project,
    definition: BlueprintInterfaceDefinition,
    registry: NodeRegistry,
) -> CanonicalBlueprintInterfaceValidationReport:
    candidate = deepcopy(project)
    candidate.blueprint_interface = normalized_canonical_interface_definition(definition)
    return validate_canonical_blueprint_interface(candidate, registry)


def apply_canonical_interface_definition(
    project: BlueprintV2Project,
    definition: BlueprintInterfaceDefinition,
    registry: NodeRegistry,
) -> BlueprintInterfaceDefinition:
    candidate = normalized_canonical_interface_definition(definition)
    report = validate_canonical_interface_authoring_definition(project, candidate, registry)
    if not report.ok:
        raise ValueError("\n".join(issue.format() for issue in report.issues))
    project.blueprint_interface = deepcopy(candidate)
    return candidate


def publish_internal_endpoint(
    definition: BlueprintInterfaceDefinition,
    endpoint: CanonicalInterfaceEndpoint,
    *,
    interface_port_id: str,
    display_name: str = "",
    required: bool | None = None,
    default=None,
    description: str = "",
) -> BlueprintInterfaceDefinition:
    port_id = str(interface_port_id or "").strip()
    if not _STABLE_ID_RE.fullmatch(port_id):
        raise ValueError(f"interface_port_id must be a stable identifier, got {port_id!r}")
    result = deepcopy(definition)
    if any(str(item.interface_port_id) == port_id for item in result.ports):
        raise ValueError(f"duplicate interface port id: {port_id}")
    if any(
        str(item.internal_node_id) == endpoint.node_id
        and str(item.internal_port_id) == endpoint.internal_port_id
        and next(
            (
                port.direction
                for port in result.ports
                if port.interface_port_id == item.interface_port_id
            ),
            "",
        )
        == endpoint.direction
        for item in result.bindings
    ):
        raise ValueError(f"internal endpoint is already exposed: {endpoint.endpoint_id}")
    result.ports.append(
        BlueprintInterfacePort(
            interface_port_id=port_id,
            display_name=str(display_name or endpoint.port_label or port_id),
            direction=endpoint.direction,
            edge_kind=endpoint.edge_kind,
            port_type=endpoint.port_type,
            required=(endpoint.required if required is None else bool(required))
            if endpoint.direction == "input"
            else False,
            multiple=bool(endpoint.multiple) if endpoint.direction == "input" else False,
            default=default if endpoint.direction == "input" else None,
            binding_policy=CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY,
            description=str(description or ""),
        )
    )
    result.bindings.append(
        BlueprintInterfaceBinding(
            interface_port_id=port_id,
            internal_node_id=endpoint.node_id,
            internal_port_id=endpoint.internal_port_id,
            binding_mode=CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE,
        )
    )
    result.revision_or_hash = canonical_interface_revision(result)
    return result


def bind_interface_port_to_internal_endpoint(
    definition: BlueprintInterfaceDefinition,
    endpoint: CanonicalInterfaceEndpoint,
    *,
    interface_port_id: str,
) -> BlueprintInterfaceDefinition:
    """Rebind one existing canonical slot to one exact internal endpoint.

    This edits only BlueprintInterfaceDefinition.  It never creates a graph edge
    or Runtime node.  Multiplicity is derived from the owning internal input.
    """

    port_id = str(interface_port_id or "").strip()
    result = deepcopy(definition)
    port = next(
        (item for item in result.ports if str(item.interface_port_id) == port_id),
        None,
    )
    if port is None:
        raise ValueError(f"unknown canonical interface port: {port_id}")
    if str(port.direction) != str(endpoint.direction):
        raise ValueError(
            f"canonical {port.direction} slot cannot bind internal {endpoint.direction} endpoint"
        )
    for binding in result.bindings:
        if str(binding.interface_port_id) == port_id:
            binding.internal_node_id = str(endpoint.node_id)
            binding.internal_port_id = str(endpoint.internal_port_id)
            binding.binding_mode = CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE
            break
    else:
        result.bindings.append(
            BlueprintInterfaceBinding(
                interface_port_id=port_id,
                internal_node_id=str(endpoint.node_id),
                internal_port_id=str(endpoint.internal_port_id),
                binding_mode=CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE,
            )
        )
    port.edge_kind = str(endpoint.edge_kind)
    port.port_type = str(endpoint.port_type)
    port.multiple = bool(endpoint.multiple) if endpoint.direction == "input" else False
    if endpoint.direction == "output":
        port.required = False
        port.default = None
    result.revision_or_hash = canonical_interface_revision(result)
    return result


__all__ = [
    "CanonicalInterfaceEndpoint",
    "enumerate_internal_interface_endpoints",
    "canonical_interface_revision",
    "make_empty_canonical_interface",
    "normalized_canonical_interface_definition",
    "validate_canonical_interface_authoring_definition",
    "apply_canonical_interface_definition",
    "publish_internal_endpoint",
    "bind_interface_port_to_internal_endpoint",
]
