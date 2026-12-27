from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Project
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.specs import PortSpec


_AUTO_DATA_LINK_LAYERS = {"data", "resource", "event"}
_PORT_NAME_ALIASES: dict[str, set[str]] = {
    "result": {"recognition", "watcher_result", "input", "value"},
    "target": {"target"},
    "template": {"template", "templates"},
    "templates": {"template", "templates"},
    "point": {"point"},
    "capture_source": {"capture_source"},
    "region": {"region"},
    "color_points": {"color_points"},
    "matched": {"condition", "case_a", "case_b", "case_c"},
}


@dataclass(frozen=True)
class AutoDataLinkProposal:
    src_node: str
    src_port: str
    dst_node: str
    dst_port: str
    kind: str
    port_type: str
    reason: str = ""

    def edge_tuple(self) -> tuple[str, str, str, str]:
        return (self.src_node, self.src_port, self.dst_node, self.dst_port)


def _node_by_id(project: BlueprintV2Project, node_id: str):
    return next((node for node in project.nodes if node.id == node_id), None)


def _incoming_edges(project: BlueprintV2Project, dst_node: str, dst_port: str) -> list[BlueprintV2Edge]:
    return [
        edge for edge in project.edges
        if edge.enabled and edge.dst_node == dst_node and edge.dst_port == dst_port
    ]


def _edge_exists(project: BlueprintV2Project, src_node: str, src_port: str, dst_node: str, dst_port: str) -> bool:
    return any(
        edge.enabled
        and edge.src_node == src_node
        and edge.src_port == src_port
        and edge.dst_node == dst_node
        and edge.dst_port == dst_port
        for edge in project.edges
    )


def _compatible_outputs(outputs: Iterable[PortSpec], dst: PortSpec) -> list[PortSpec]:
    return [
        src for src in outputs
        if src.layer == dst.layer
        and src.layer in _AUTO_DATA_LINK_LAYERS
        and src.port_type == dst.port_type
    ]


def _port_name_score(src: PortSpec, dst: PortSpec) -> int:
    if src.name == dst.name:
        return 100
    aliases = _PORT_NAME_ALIASES.get(src.name, set())
    if dst.name in aliases:
        return 80
    # Common bridge pattern: vision.result -> target.from_recognition.recognition.
    if src.port_type == "recognition_result" and src.name == "result" and dst.name in {"recognition", "watcher_result"}:
        return 75
    # Common ActionTarget pattern: any target producer -> any target consumer.
    if src.port_type == "action_target" and src.name == "target" and dst.name == "target":
        return 75
    return 10


def propose_auto_data_links(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    src_node_id: str,
    dst_node_id: str,
) -> list[AutoDataLinkProposal]:
    """Propose explicit data/resource/event edges after an exec edge is created.

    This is editor sugar only. It never performs implicit conversion and it never
    means data wires schedule execution. Returned proposals are exact PortSpec
    matches and must be materialized as visible BlueprintV2Edge objects.
    """
    src_node = _node_by_id(project, src_node_id)
    dst_node = _node_by_id(project, dst_node_id)
    if src_node is None or dst_node is None or src_node.id == dst_node.id:
        return []
    try:
        src_spec = registry.get(src_node.spec)
        dst_spec = registry.get(dst_node.spec)
    except Exception:
        return []

    proposals: list[AutoDataLinkProposal] = []
    for dst_port in dst_spec.inputs:
        if dst_port.layer not in _AUTO_DATA_LINK_LAYERS:
            continue
        if not dst_port.multiple and _incoming_edges(project, dst_node.id, dst_port.name):
            continue
        candidates = _compatible_outputs(src_spec.outputs, dst_port)
        if not candidates:
            continue
        scored = sorted(((_port_name_score(src, dst_port), src) for src in candidates), key=lambda item: item[0], reverse=True)
        best_score = scored[0][0]
        best = [src for score, src in scored if score == best_score]
        # Strict Port UX rule: do not guess when multiple source ports are equally good.
        if len(best) != 1:
            continue
        src_port = best[0]
        if _edge_exists(project, src_node.id, src_port.name, dst_node.id, dst_port.name):
            continue
        proposals.append(
            AutoDataLinkProposal(
                src_node=src_node.id,
                src_port=src_port.name,
                dst_node=dst_node.id,
                dst_port=dst_port.name,
                kind=src_port.layer,
                port_type=src_port.port_type,
                reason=f"auto_data_link:{src_port.layer}/{src_port.port_type}",
            )
        )
    return proposals
