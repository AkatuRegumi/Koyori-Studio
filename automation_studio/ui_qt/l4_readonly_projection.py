from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node
from automation_studio.nodes import default_registry

from .documents.models import BlueprintDocument
from .project_navigation import ModuleEntryViewModel
from .spatial_runtime_overlay import (
    SpatialRuntimeOverlaySnapshot,
    SpatialRuntimeState,
)

L4_READONLY_PROJECTION_SCHEMA = "l4_readonly_blueprint_projection_v0_1"
L4_READONLY_PROJECTION_CONTRACT = (
    "canonical_blueprint_document_temporary_immutable_single_run_readonly_projection_v0_1"
)


class L4ProjectionAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    PARTIAL = "PARTIAL"
    NOT_AVAILABLE = "NOT_AVAILABLE"


@dataclass(frozen=True, slots=True)
class L4PortProjection:
    port_id: str
    label: str
    direction: str
    layer: str
    port_type: str
    required: bool
    source_node_id: str
    source_spec_id: str


@dataclass(frozen=True, slots=True)
class L4NodeProjection:
    node_id: str
    spec_id: str
    label: str
    x: float
    y: float
    enabled: bool
    input_ports: tuple[L4PortProjection, ...]
    output_ports: tuple[L4PortProjection, ...]
    runtime_state: str = ""
    runtime_source_identity: str = ""
    evidence_count: int = 0
    failure_count: int = 0
    availability: L4ProjectionAvailability = L4ProjectionAvailability.AVAILABLE


@dataclass(frozen=True, slots=True)
class L4EdgeProjection:
    edge_id: str
    source_node_id: str
    source_port_id: str
    target_node_id: str
    target_port_id: str
    edge_kind: str
    enabled: bool
    runtime_state: str = ""
    runtime_source_identity: str = ""


@dataclass(frozen=True, slots=True)
class L4ReadOnlyProjection:
    schema: str
    contract: str
    project_id: str
    module_id: str
    document_id: str
    blueprint_path: str
    run_id: str
    nodes: tuple[L4NodeProjection, ...]
    edges: tuple[L4EdgeProjection, ...]
    diagnostic_codes: tuple[str, ...]
    availability: L4ProjectionAvailability
    readonly: bool = True
    serialized: bool = False
    independent_selection_truth: bool = False
    independent_layout_persistence: bool = False
    blueprint_mutation_allowed: bool = False

    def __post_init__(self) -> None:
        if self.schema != L4_READONLY_PROJECTION_SCHEMA:
            raise ValueError("unexpected L4 readonly projection schema")
        if self.contract != L4_READONLY_PROJECTION_CONTRACT:
            raise ValueError("unexpected L4 readonly projection contract")
        if not self.readonly or self.serialized or self.blueprint_mutation_allowed:
            raise ValueError("L4 projection must stay temporary and readonly")
        if self.independent_selection_truth or self.independent_layout_persistence:
            raise ValueError("L4 projection cannot own selection or layout truth")

    def node(self, node_id: str) -> L4NodeProjection | None:
        target = str(node_id or "")
        return next((item for item in self.nodes if item.node_id == target), None)


@dataclass(frozen=True, slots=True)
class _RuntimeMarker:
    state: str
    source_identity: str
    evidence_count: int
    failure_count: int


def _node_runtime_marker(
    node_id: str,
    overlay: SpatialRuntimeOverlaySnapshot | None,
) -> _RuntimeMarker:
    """Return only exact current-run mappings.

    The projection intentionally does not parse labels, details or event order.  A
    runtime fact is attached to a Blueprint node only when its authoritative
    ``source_identity`` exactly equals the canonical node id.
    """

    if overlay is None or not overlay.accepted:
        return _RuntimeMarker("", "", 0, 0)
    exact_entities = tuple(
        item for item in overlay.entities if item.source_identity == node_id
    )
    exact_paths = tuple(
        item for item in overlay.paths if item.source_identity == node_id
    )
    candidates = (*exact_entities, *exact_paths)
    if not candidates:
        return _RuntimeMarker("", "", 0, 0)
    states = tuple(
        str(getattr(getattr(item, "state", None), "value", "") or "")
        for item in candidates
    )
    failure_states = {
        SpatialRuntimeState.FAILED.value,
        SpatialRuntimeState.INVALID.value,
        SpatialRuntimeState.REFUSED.value,
    }
    evidence_count = sum(
        1
        for item in candidates
        if str(getattr(getattr(item, "channel", None), "value", "")) == "EVIDENCE"
    )
    failure_count = sum(1 for value in states if value in failure_states)
    state = next((value for value in states if value in failure_states), states[0])
    return _RuntimeMarker(state, node_id, evidence_count, failure_count)


def _edge_runtime_marker(
    edge_id: str,
    overlay: SpatialRuntimeOverlaySnapshot | None,
) -> tuple[str, str]:
    if overlay is None or not overlay.accepted:
        return "", ""
    exact = next(
        (item for item in overlay.paths if item.source_identity == edge_id),
        None,
    )
    if exact is None:
        return "", ""
    return str(exact.state.value), str(exact.source_identity)


def _ports_for_node(node: BlueprintV2Node) -> tuple[tuple[L4PortProjection, ...], tuple[L4PortProjection, ...]]:
    registry = default_registry()
    if not registry.has(node.spec):
        return (), ()
    spec = registry.get(node.spec)

    def rows(items: Iterable) -> tuple[L4PortProjection, ...]:
        return tuple(
            L4PortProjection(
                port_id=str(port.name),
                label=str(port.label or port.name),
                direction=str(port.direction),
                layer=str(port.layer),
                port_type=str(port.port_type),
                required=bool(port.required),
                source_node_id=str(node.id),
                source_spec_id=str(node.spec),
            )
            for port in items
        )

    return rows(spec.inputs), rows(spec.outputs)


def _bounded_edges(
    edges: Iterable[BlueprintV2Edge],
    node_ids: frozenset[str],
    overlay: SpatialRuntimeOverlaySnapshot | None,
    *,
    maximum: int,
) -> tuple[L4EdgeProjection, ...]:
    accepted: list[L4EdgeProjection] = []
    for edge in edges:
        if edge.src_node not in node_ids or edge.dst_node not in node_ids:
            continue
        runtime_state, runtime_source = _edge_runtime_marker(edge.id, overlay)
        accepted.append(
            L4EdgeProjection(
                edge_id=str(edge.id),
                source_node_id=str(edge.src_node),
                source_port_id=str(edge.src_port),
                target_node_id=str(edge.dst_node),
                target_port_id=str(edge.dst_port),
                edge_kind=str(edge.kind),
                enabled=bool(edge.enabled),
                runtime_state=runtime_state,
                runtime_source_identity=runtime_source,
            )
        )
        if len(accepted) >= maximum:
            break
    return tuple(accepted)


def build_l4_readonly_projection(
    *,
    project_id: str,
    module: ModuleEntryViewModel,
    document: BlueprintDocument | None,
    overlay: SpatialRuntimeOverlaySnapshot | None,
    associated_node_ids: Iterable[str] | None = None,
    maximum_nodes: int = 24,
    maximum_edges: int = 48,
) -> L4ReadOnlyProjection:
    """Build a bounded immutable L4 view from one exact canonical document.

    The function never opens documents, changes selection, mutates Blueprint state or
    creates a runtime association.  Exact resolution and Portal handoff remain caller
    responsibilities.
    """

    module_id = str(module.identity.module_id)
    diagnostics: list[str] = []
    if document is None:
        diagnostics.append("BLUEPRINT_DOCUMENT_NOT_AVAILABLE")
        return L4ReadOnlyProjection(
            schema=L4_READONLY_PROJECTION_SCHEMA,
            contract=L4_READONLY_PROJECTION_CONTRACT,
            project_id=str(project_id or ""),
            module_id=module_id,
            document_id="",
            blueprint_path="",
            run_id="",
            nodes=(),
            edges=(),
            diagnostic_codes=tuple(diagnostics),
            availability=L4ProjectionAvailability.NOT_AVAILABLE,
        )

    editing = module.local_editing_facts
    associated_ids = tuple(
        str(item)
        for item in (
            associated_node_ids
            if associated_node_ids is not None
            else (editing.associated_node_ids if editing is not None else ())
        )
        if str(item or "")
    )
    if not associated_ids:
        diagnostics.append("NODE_ASSOCIATION_NOT_AVAILABLE")
    by_id = {str(node.id): node for node in tuple(document.project.nodes or ())}
    exact_nodes = [by_id[node_id] for node_id in associated_ids if node_id in by_id]
    missing_ids = tuple(node_id for node_id in associated_ids if node_id not in by_id)
    if missing_ids:
        diagnostics.append("ASSOCIATED_NODE_ID_NOT_FOUND")
    if len(exact_nodes) > maximum_nodes:
        diagnostics.append("L4_NODE_MATERIALIZATION_BOUNDED")
        exact_nodes = exact_nodes[:maximum_nodes]

    nodes: list[L4NodeProjection] = []
    for node in exact_nodes:
        input_ports, output_ports = _ports_for_node(node)
        marker = _node_runtime_marker(str(node.id), overlay)
        registry = default_registry()
        spec_known = registry.has(str(node.spec))
        if not spec_known:
            diagnostics.append("NODE_SPEC_NOT_AVAILABLE")
        label = str(node.title or "")
        if not label and spec_known:
            label = str(registry.get(str(node.spec)).label)
        if not label:
            label = str(node.spec)
        nodes.append(
            L4NodeProjection(
                node_id=str(node.id),
                spec_id=str(node.spec),
                label=label,
                x=float(node.position.x),
                y=float(node.position.y),
                enabled=bool(node.enabled),
                input_ports=input_ports,
                output_ports=output_ports,
                runtime_state=marker.state,
                runtime_source_identity=marker.source_identity,
                evidence_count=marker.evidence_count,
                failure_count=marker.failure_count,
                availability=(
                    L4ProjectionAvailability.AVAILABLE
                    if spec_known
                    else L4ProjectionAvailability.PARTIAL
                ),
            )
        )

    node_ids = frozenset(item.node_id for item in nodes)
    edges = _bounded_edges(
        tuple(document.project.edges or ()),
        node_ids,
        overlay,
        maximum=max(0, int(maximum_edges)),
    )
    if overlay is None or not overlay.accepted:
        diagnostics.append("RUNTIME_FACT_NOT_AVAILABLE")
    availability = (
        L4ProjectionAvailability.AVAILABLE
        if nodes and not missing_ids
        else L4ProjectionAvailability.PARTIAL
        if nodes
        else L4ProjectionAvailability.NOT_AVAILABLE
    )
    return L4ReadOnlyProjection(
        schema=L4_READONLY_PROJECTION_SCHEMA,
        contract=L4_READONLY_PROJECTION_CONTRACT,
        project_id=str(project_id or ""),
        module_id=module_id,
        document_id=str(document.document_id),
        blueprint_path=(
            str(document.project_path) if document.project_path is not None else ""
        ),
        run_id=(str(overlay.run_id) if overlay is not None and overlay.accepted else ""),
        nodes=tuple(nodes),
        edges=edges,
        diagnostic_codes=tuple(dict.fromkeys(diagnostics)),
        availability=availability,
    )
