from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceBinding,
    BlueprintV2Edge,
    BlueprintV2Node,
    SubBlueprintInstance,
)
from automation_studio.instance_authoring_projection import (
    CanonicalInstanceAuthoringProjection,
    project_canonical_instances_for_authoring,
)
from automation_studio.nodes.registry import NodeRegistry

INSTANCE_CHILD_DETAIL_ORIGIN_X = 26.0
INSTANCE_CHILD_DETAIL_MIN_ORIGIN_Y = 212.0

DETAIL_LEVEL_FAR = "far"
DETAIL_LEVEL_MEDIUM = "medium"
DETAIL_LEVEL_NEAR = "near"
DETAIL_LEVEL_VERY_NEAR = "very_near"
DETAIL_LEVELS = (
    DETAIL_LEVEL_FAR,
    DETAIL_LEVEL_MEDIUM,
    DETAIL_LEVEL_NEAR,
    DETAIL_LEVEL_VERY_NEAR,
)


@dataclass(frozen=True)
class InstanceChildObjectProjection:
    hierarchical_id: str
    source_object_id: str
    object_kind: Literal["node", "instance"]
    local_x: float
    local_y: float
    source_x: float
    source_y: float
    node: BlueprintV2Node | None = None
    instance: SubBlueprintInstance | None = None
    nested_projection: CanonicalInstanceAuthoringProjection | None = None


@dataclass(frozen=True)
class InstanceChildEdgeProjection:
    hierarchical_id: str
    source_edge: BlueprintV2Edge
    src_hierarchical_id: str
    dst_hierarchical_id: str


@dataclass(frozen=True)
class InstanceInterfaceBindingProjection:
    hierarchical_id: str
    source_binding: BlueprintInterfaceBinding
    target_hierarchical_id: str
    interface_port_id: str
    direction: str
    edge_kind: str


@dataclass(frozen=True)
class CanonicalInstanceChildDetailProjection:
    instance_id: str
    instance_path: str
    definition_document_id: str
    definition_path: str
    base_origin_x: float
    base_origin_y: float
    inline_offset_x: float
    inline_offset_y: float
    origin_x: float
    origin_y: float
    objects: tuple[InstanceChildObjectProjection, ...]
    edges: tuple[InstanceChildEdgeProjection, ...]
    bindings: tuple[InstanceInterfaceBindingProjection, ...]

    @property
    def object_map(self) -> dict[str, InstanceChildObjectProjection]:
        return {item.hierarchical_id: item for item in self.objects}

    @property
    def source_object_map(self) -> dict[str, InstanceChildObjectProjection]:
        return {item.source_object_id: item for item in self.objects}


def instance_child_detail_origin(composite_height: float) -> tuple[float, float]:
    """Return the stable instance-local origin for child definition coordinates.

    This translation is derived only from the composite shell geometry. It does not
    inspect, recenter, scale, clamp, sort or otherwise rewrite child coordinates.
    """

    return (
        INSTANCE_CHILD_DETAIL_ORIGIN_X,
        max(float(composite_height) + 80.0, INSTANCE_CHILD_DETAIL_MIN_ORIGIN_Y),
    )


def semantic_detail_level_for_scale(previous: str, scale: float) -> str:
    """Resolve rendering density with hysteresis.

    The result is presentation-only. It does not mutate navigation, object identity,
    parent/child ownership, Blueprint data or RuntimePlan semantics.
    """

    current = previous if previous in DETAIL_LEVELS else DETAIL_LEVEL_MEDIUM
    value = max(0.01, float(scale))

    if current == DETAIL_LEVEL_FAR:
        if value >= 2.18:
            return DETAIL_LEVEL_VERY_NEAR
        if value >= 1.34:
            return DETAIL_LEVEL_NEAR
        if value >= 0.68:
            return DETAIL_LEVEL_MEDIUM
        return DETAIL_LEVEL_FAR
    if current == DETAIL_LEVEL_MEDIUM:
        if value < 0.54:
            return DETAIL_LEVEL_FAR
        if value >= 2.18:
            return DETAIL_LEVEL_VERY_NEAR
        if value >= 1.34:
            return DETAIL_LEVEL_NEAR
        return DETAIL_LEVEL_MEDIUM
    if current == DETAIL_LEVEL_NEAR:
        if value < 0.54:
            return DETAIL_LEVEL_FAR
        if value < 1.14:
            return DETAIL_LEVEL_MEDIUM
        if value >= 2.18:
            return DETAIL_LEVEL_VERY_NEAR
        return DETAIL_LEVEL_NEAR
    if value < 0.54:
        return DETAIL_LEVEL_FAR
    if value < 1.14:
        return DETAIL_LEVEL_MEDIUM
    if value < 1.86:
        return DETAIL_LEVEL_NEAR
    return DETAIL_LEVEL_VERY_NEAR


def project_instance_child_detail(
    projection: CanonicalInstanceAuthoringProjection,
    registry: NodeRegistry,
    *,
    composite_height: float,
) -> CanonicalInstanceChildDetailProjection | None:
    """Project one pinned child definition into stable instance-local geometry.

    Child source positions are copied exactly and composed with one fixed local
    translation. There is deliberately no child-bounds normalization or substitute
    layout. Nested canonical instances remain composite objects at this detail layer.
    """

    definition = projection.definition
    interface = projection.interface
    if definition is None or interface is None or projection.definition_path is None:
        return None

    base_origin_x, base_origin_y = instance_child_detail_origin(composite_height)
    inline_offset = getattr(projection.instance, "inline_detail_offset", None)
    inline_offset_x = float(getattr(inline_offset, "x", 0.0) or 0.0)
    inline_offset_y = float(getattr(inline_offset, "y", 0.0) or 0.0)
    origin_x = base_origin_x + inline_offset_x
    origin_y = base_origin_y + inline_offset_y
    instance_path = projection.instance_id
    nested = project_canonical_instances_for_authoring(
        definition,
        registry,
        source_path=projection.definition_path,
    ) if definition.subblueprint_instances else {}

    objects: list[InstanceChildObjectProjection] = []
    for node in definition.nodes:
        source_x = float(node.position.x)
        source_y = float(node.position.y)
        objects.append(
            InstanceChildObjectProjection(
                hierarchical_id=f"{instance_path}/{node.id}",
                source_object_id=str(node.id),
                object_kind="node",
                local_x=origin_x + source_x,
                local_y=origin_y + source_y,
                source_x=source_x,
                source_y=source_y,
                node=node,
            )
        )

    for child_instance in definition.subblueprint_instances:
        child_id = str(child_instance.instance_id or "")
        source_x = float(child_instance.position.x)
        source_y = float(child_instance.position.y)
        objects.append(
            InstanceChildObjectProjection(
                hierarchical_id=f"{instance_path}/{child_id}",
                source_object_id=child_id,
                object_kind="instance",
                local_x=origin_x + source_x,
                local_y=origin_y + source_y,
                source_x=source_x,
                source_y=source_y,
                instance=child_instance,
                nested_projection=nested.get(child_id),
            )
        )

    by_source = {item.source_object_id: item for item in objects}
    edges: list[InstanceChildEdgeProjection] = []
    for edge in definition.edges:
        src = by_source.get(str(edge.src_node))
        dst = by_source.get(str(edge.dst_node))
        if src is None or dst is None:
            continue
        edges.append(
            InstanceChildEdgeProjection(
                hierarchical_id=f"{instance_path}/{edge.id}",
                source_edge=edge,
                src_hierarchical_id=src.hierarchical_id,
                dst_hierarchical_id=dst.hierarchical_id,
            )
        )

    interface_ports = {
        str(port.interface_port_id): port
        for port in interface.ports
        if str(port.interface_port_id)
    }
    bindings: list[InstanceInterfaceBindingProjection] = []
    for binding in interface.bindings:
        target = by_source.get(str(binding.internal_node_id))
        port = interface_ports.get(str(binding.interface_port_id))
        if target is None or port is None:
            continue
        bindings.append(
            InstanceInterfaceBindingProjection(
                hierarchical_id=f"{instance_path}/@binding/{binding.interface_port_id}",
                source_binding=binding,
                target_hierarchical_id=target.hierarchical_id,
                interface_port_id=str(binding.interface_port_id),
                direction=str(port.direction),
                edge_kind=str(port.edge_kind),
            )
        )

    return CanonicalInstanceChildDetailProjection(
        instance_id=projection.instance_id,
        instance_path=instance_path,
        definition_document_id=projection.definition_document_id,
        definition_path=str(projection.definition_path),
        base_origin_x=base_origin_x,
        base_origin_y=base_origin_y,
        inline_offset_x=inline_offset_x,
        inline_offset_y=inline_offset_y,
        origin_x=origin_x,
        origin_y=origin_y,
        objects=tuple(objects),
        edges=tuple(edges),
        bindings=tuple(bindings),
    )


__all__ = [
    "CanonicalInstanceChildDetailProjection",
    "InstanceChildObjectProjection",
    "InstanceChildEdgeProjection",
    "InstanceInterfaceBindingProjection",
    "DETAIL_LEVEL_FAR",
    "DETAIL_LEVEL_MEDIUM",
    "DETAIL_LEVEL_NEAR",
    "DETAIL_LEVEL_VERY_NEAR",
    "DETAIL_LEVELS",
    "instance_child_detail_origin",
    "semantic_detail_level_for_scale",
    "project_instance_child_detail",
]
