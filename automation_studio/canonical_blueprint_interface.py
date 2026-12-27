from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from automation_studio.blueprint_v2.models import (
    CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE,
    CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY,
    CANONICAL_BLUEPRINT_INTERFACE_CONTRACT,
    CANONICAL_BLUEPRINT_INTERFACE_VERSION,
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
)
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.port_compatibility import port_type_compatible
from automation_studio.nodes.specs import PortSpec

CANONICAL_BLUEPRINT_INTERFACE_VALIDATION_SCHEMA = (
    "canonical_blueprint_interface_validation_v0_1"
)
CANONICAL_BLUEPRINT_INTERFACE_SUPPORTED_EDGE_KINDS = frozenset(
    {"exec", "data", "resource"}
)
CANONICAL_BLUEPRINT_INTERFACE_EVENT_DIAGNOSTIC = (
    "CANONICAL_BLUEPRINT_INTERFACE_EVENT_RUNTIME_SEMANTICS_NOT_AVAILABLE"
)

_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")


@dataclass(frozen=True)
class CanonicalBlueprintInterfaceIssue:
    code: str
    message: str
    interface_port_id: str = ""
    internal_node_id: str = ""
    internal_port_id: str = ""

    def format(self) -> str:
        context: list[str] = []
        if self.interface_port_id:
            context.append(f"interface_port={self.interface_port_id}")
        if self.internal_node_id:
            context.append(f"internal_node={self.internal_node_id}")
        if self.internal_port_id:
            context.append(f"internal_port={self.internal_port_id}")
        suffix = f" ({', '.join(context)})" if context else ""
        return f"{self.code}{suffix}: {self.message}"


@dataclass
class CanonicalBlueprintInterfaceValidationReport:
    schema: str = CANONICAL_BLUEPRINT_INTERFACE_VALIDATION_SCHEMA
    issues: list[CanonicalBlueprintInterfaceIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def error(
        self,
        code: str,
        message: str,
        *,
        interface_port_id: str = "",
        internal_node_id: str = "",
        internal_port_id: str = "",
    ) -> None:
        self.issues.append(
            CanonicalBlueprintInterfaceIssue(
                code=code,
                message=message,
                interface_port_id=interface_port_id,
                internal_node_id=internal_node_id,
                internal_port_id=internal_port_id,
            )
        )


def _find_port(
    ports: Iterable[PortSpec], port_id: str
) -> PortSpec | None:
    return next((port for port in ports if port.name == port_id), None)


def _validate_stable_id(
    report: CanonicalBlueprintInterfaceValidationReport,
    *,
    code: str,
    label: str,
    value: str,
    interface_port_id: str = "",
) -> None:
    if not value:
        report.error(
            f"{code}_MISSING",
            f"{label} is empty",
            interface_port_id=interface_port_id,
        )
    elif not _STABLE_ID_RE.fullmatch(value):
        report.error(
            f"{code}_INVALID",
            f"{label} must be a stable identifier, got {value!r}",
            interface_port_id=interface_port_id,
        )


def _validate_interface_port(
    report: CanonicalBlueprintInterfaceValidationReport,
    port: BlueprintInterfacePort,
    *,
    seen_port_ids: set[str],
) -> None:
    port_id = str(port.interface_port_id or "").strip()
    _validate_stable_id(
        report,
        code="CANONICAL_BLUEPRINT_INTERFACE_PORT_ID",
        label="interface_port_id",
        value=port_id,
        interface_port_id=port_id,
    )
    folded = port_id.casefold()
    if port_id and folded in seen_port_ids:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_PORT_ID_DUPLICATE",
            f"duplicate interface port id {port_id!r}",
            interface_port_id=port_id,
        )
    seen_port_ids.add(folded)

    direction = str(port.direction or "")
    if direction not in {"input", "output"}:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_PORT_DIRECTION_INVALID",
            f"direction must be input/output, got {direction!r}",
            interface_port_id=port_id,
        )

    edge_kind = str(port.edge_kind or "")
    if edge_kind == "event":
        report.error(
            CANONICAL_BLUEPRINT_INTERFACE_EVENT_DIAGNOSTIC,
            "generic event interface ports are not executable until canonical event semantics exist",
            interface_port_id=port_id,
        )
    elif edge_kind not in CANONICAL_BLUEPRINT_INTERFACE_SUPPORTED_EDGE_KINDS:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_EDGE_KIND_UNSUPPORTED",
            f"edge_kind must be exec/data/resource, got {edge_kind!r}",
            interface_port_id=port_id,
        )

    if not str(port.port_type or "").strip():
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_PORT_TYPE_MISSING",
            "port_type is empty",
            interface_port_id=port_id,
        )

    if port.binding_policy != CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY_UNSUPPORTED",
            (
                "binding_policy must be "
                f"{CANONICAL_BLUEPRINT_INTERFACE_BINDING_POLICY!r}, got {port.binding_policy!r}"
            ),
            interface_port_id=port_id,
        )
    if port.multiple and direction != "input":
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_OUTPUT_MULTIPLE_INVALID",
            "multiple=True is supported only for canonical input ports",
            interface_port_id=port_id,
        )
        # Preserve the historical fail-closed diagnostic as a compatibility
        # alias for unsupported output/event multiplicity.  Canonical input
        # multiplicity is now supported when it exactly mirrors the internal
        # PortSpec.multiple contract.
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_MULTIPLE_NOT_AVAILABLE",
            "multiple=True is not available for canonical output ports",
            interface_port_id=port_id,
        )

    if direction == "output":
        if port.required:
            report.error(
                "CANONICAL_BLUEPRINT_INTERFACE_OUTPUT_REQUIRED_INVALID",
                "output ports cannot be required",
                interface_port_id=port_id,
            )
        if port.default is not None:
            report.error(
                "CANONICAL_BLUEPRINT_INTERFACE_OUTPUT_DEFAULT_INVALID",
                "output ports cannot declare a default",
                interface_port_id=port_id,
            )
    elif direction == "input":
        if port.required and port.default is not None:
            report.error(
                "CANONICAL_BLUEPRINT_INTERFACE_REQUIRED_DEFAULT_CONFLICT",
                "an input cannot be both required and defaulted",
                interface_port_id=port_id,
            )
        if port.default is not None and edge_kind != "data":
            report.error(
                "CANONICAL_BLUEPRINT_INTERFACE_DEFAULT_KIND_INVALID",
                "defaults are supported only for data input ports",
                interface_port_id=port_id,
            )


def _validate_binding(
    report: CanonicalBlueprintInterfaceValidationReport,
    project: BlueprintV2Project,
    registry: NodeRegistry,
    definition: BlueprintInterfaceDefinition,
    binding: BlueprintInterfaceBinding,
    *,
    ports_by_id: dict[str, BlueprintInterfacePort],
    seen_interface_binding_ids: set[str],
    seen_internal_endpoints: set[tuple[str, str, str]],
) -> None:
    port_id = str(binding.interface_port_id or "").strip()
    node_id = str(binding.internal_node_id or "").strip()
    internal_port_id = str(binding.internal_port_id or "").strip()

    if binding.binding_mode != CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE_UNSUPPORTED",
            (
                "binding_mode must be "
                f"{CANONICAL_BLUEPRINT_INTERFACE_BINDING_MODE!r}, got {binding.binding_mode!r}"
            ),
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )

    if not port_id:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_BINDING_PORT_ID_MISSING",
            "binding interface_port_id is empty",
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
        return
    if port_id in seen_interface_binding_ids:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_BINDING_DUPLICATE",
            "an interface port may have exactly one binding",
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
    seen_interface_binding_ids.add(port_id)

    port = ports_by_id.get(port_id)
    if port is None:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_BINDING_PORT_UNKNOWN",
            "binding references an undeclared interface port",
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
        return

    node_map = project.node_map()
    node = node_map.get(node_id)
    if node is None:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_INTERNAL_NODE_MISSING",
            "binding references a missing internal node",
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
        return
    if not registry.has(node.spec):
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_INTERNAL_SPEC_UNKNOWN",
            f"internal node spec {node.spec!r} is not registered",
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
        return

    spec = registry.get(node.spec)
    direction = str(port.direction or "")
    if direction == "input":
        internal_port = _find_port(spec.inputs, internal_port_id)
    elif direction == "output":
        internal_port = _find_port(spec.outputs, internal_port_id)
    else:
        return

    if internal_port is None:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_INTERNAL_PORT_MISSING",
            (
                f"internal {direction or 'unknown'} port {node_id}.{internal_port_id} "
                f"is not declared by {spec.spec_id}"
            ),
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
        return

    endpoint_key = (direction, node_id, internal_port_id)
    if endpoint_key in seen_internal_endpoints:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_INTERNAL_ENDPOINT_DUPLICATE",
            "one internal endpoint cannot back multiple external ports in v0.1",
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
    seen_internal_endpoints.add(endpoint_key)

    if bool(port.multiple) != bool(getattr(internal_port, "multiple", False)):
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_MULTIPLE_MISMATCH",
            (
                f"interface multiple={bool(port.multiple)!r} does not match internal "
                f"port multiple={bool(getattr(internal_port, 'multiple', False))!r}"
            ),
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )

    if internal_port.layer != port.edge_kind:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_EDGE_KIND_MISMATCH",
            (
                f"interface edge_kind {port.edge_kind!r} does not match internal "
                f"port layer {internal_port.layer!r}"
            ),
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )
    type_compatible = (
        port_type_compatible(port.port_type, internal_port.port_type)
        if direction == "input"
        else port_type_compatible(
            internal_port.port_type,
            port.port_type,
            source_policy=str(getattr(internal_port, "type_policy", "strict") or "strict"),
        )
    )
    if not type_compatible:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_PORT_TYPE_MISMATCH",
            (
                f"interface port_type {port.port_type!r} does not match internal "
                f"port_type {internal_port.port_type!r}"
            ),
            interface_port_id=port_id,
            internal_node_id=node_id,
            internal_port_id=internal_port_id,
        )


def validate_canonical_blueprint_interface(
    project: BlueprintV2Project,
    registry: NodeRegistry,
) -> CanonicalBlueprintInterfaceValidationReport:
    report = CanonicalBlueprintInterfaceValidationReport()
    definition = project.blueprint_interface
    if definition is None:
        return report

    if definition.contract != CANONICAL_BLUEPRINT_INTERFACE_CONTRACT:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_CONTRACT_UNSUPPORTED",
            (
                f"contract must be {CANONICAL_BLUEPRINT_INTERFACE_CONTRACT!r}, "
                f"got {definition.contract!r}"
            ),
        )
    if definition.version != CANONICAL_BLUEPRINT_INTERFACE_VERSION:
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_VERSION_UNSUPPORTED",
            (
                f"version must be {CANONICAL_BLUEPRINT_INTERFACE_VERSION}, "
                f"got {definition.version!r}"
            ),
        )

    _validate_stable_id(
        report,
        code="CANONICAL_BLUEPRINT_INTERFACE_ID",
        label="interface_id",
        value=str(definition.interface_id or "").strip(),
    )
    _validate_stable_id(
        report,
        code="CANONICAL_BLUEPRINT_INTERFACE_DEFINITION_DOCUMENT_ID",
        label="definition_document_id",
        value=str(definition.definition_document_id or "").strip(),
    )
    if not str(definition.revision_or_hash or "").strip():
        report.error(
            "CANONICAL_BLUEPRINT_INTERFACE_REVISION_OR_HASH_MISSING",
            "revision_or_hash is required so future instances can pin the definition",
        )

    seen_port_ids: set[str] = set()
    for port in definition.ports:
        _validate_interface_port(report, port, seen_port_ids=seen_port_ids)

    ports_by_id = {
        str(port.interface_port_id or "").strip(): port
        for port in definition.ports
        if str(port.interface_port_id or "").strip()
    }
    seen_interface_binding_ids: set[str] = set()
    seen_internal_endpoints: set[tuple[str, str, str]] = set()
    for binding in definition.bindings:
        _validate_binding(
            report,
            project,
            registry,
            definition,
            binding,
            ports_by_id=ports_by_id,
            seen_interface_binding_ids=seen_interface_binding_ids,
            seen_internal_endpoints=seen_internal_endpoints,
        )

    for port_id in ports_by_id:
        if port_id not in seen_interface_binding_ids:
            report.error(
                "CANONICAL_BLUEPRINT_INTERFACE_BINDING_MISSING",
                "every canonical interface port requires one exact internal endpoint binding",
                interface_port_id=port_id,
            )

    return report


__all__ = [
    "CANONICAL_BLUEPRINT_INTERFACE_VALIDATION_SCHEMA",
    "CANONICAL_BLUEPRINT_INTERFACE_SUPPORTED_EDGE_KINDS",
    "CANONICAL_BLUEPRINT_INTERFACE_EVENT_DIAGNOSTIC",
    "CanonicalBlueprintInterfaceIssue",
    "CanonicalBlueprintInterfaceValidationReport",
    "validate_canonical_blueprint_interface",
]
