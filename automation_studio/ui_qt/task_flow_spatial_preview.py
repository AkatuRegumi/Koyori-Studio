from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from automation_studio.nodes.task_flow import (
    TASK_CAPABILITY_INVOCATION_SPEC_ID,
    TASK_GOAL_SPEC_ID,
    TASK_MODULE_REFERENCE_SPEC_ID,
)

TASK_FLOW_SPATIAL_PREVIEW_SCHEMA = "task_flow_spatial_preview_v0_1"
TASK_FLOW_SPATIAL_PREVIEW_CONTRACT = (
    "readonly_existing_blueprint_identity_task_flow_spatial_preview_v0_1"
)
MAX_TASK_FLOW_PREVIEW_NODES = 16
MAX_TASK_FLOW_PREVIEW_EDGES = 24


class TaskFlowPreviewNodeKind(str, Enum):
    GOAL = "GOAL"
    MODULE_REFERENCE = "MODULE_REFERENCE"
    CAPABILITY_INVOCATION = "CAPABILITY_INVOCATION"


_SPEC_TO_KIND = {
    TASK_GOAL_SPEC_ID: TaskFlowPreviewNodeKind.GOAL,
    TASK_MODULE_REFERENCE_SPEC_ID: TaskFlowPreviewNodeKind.MODULE_REFERENCE,
    TASK_CAPABILITY_INVOCATION_SPEC_ID: TaskFlowPreviewNodeKind.CAPABILITY_INVOCATION,
}


@dataclass(frozen=True, slots=True)
class TaskFlowPreviewNode:
    node_id: str
    spec_id: str
    kind: TaskFlowPreviewNodeKind
    label: str
    x: float
    y: float
    enabled: bool


@dataclass(frozen=True, slots=True)
class TaskFlowPreviewEdge:
    edge_id: str
    source_node_id: str
    source_port: str
    target_node_id: str
    target_port: str
    kind: str
    enabled: bool


@dataclass(frozen=True, slots=True)
class TaskFlowSpatialPreview:
    schema: str
    contract: str
    project_uid: str
    blueprint_source_identity: str
    nodes: tuple[TaskFlowPreviewNode, ...]
    edges: tuple[TaskFlowPreviewEdge, ...]
    source_node_count: int
    source_edge_count: int
    truncated: bool

    def node(self, node_id: str) -> TaskFlowPreviewNode | None:
        target = str(node_id or "")
        return next((item for item in self.nodes if item.node_id == target), None)


def _node_label(node: Any) -> str:
    title = str(getattr(node, "title", "") or "").strip()
    if title:
        return title
    spec = str(getattr(node, "spec", "") or "")
    if spec == TASK_GOAL_SPEC_ID:
        return str(getattr(node, "params", {}).get("goal_name", "") or "任务目标")
    if spec == TASK_MODULE_REFERENCE_SPEC_ID:
        return str(getattr(node, "params", {}).get("module_id", "") or "模块引用")
    return "能力调用"


def build_task_flow_spatial_preview(
    project: Any,
    *,
    project_uid: str,
    blueprint_source_identity: str,
) -> TaskFlowSpatialPreview:
    """Project the saved Task Flow without creating another graph or edit truth."""

    source_nodes = tuple(
        node
        for node in tuple(getattr(project, "nodes", ()) or ())
        if str(getattr(node, "spec", "") or "") in _SPEC_TO_KIND
    )
    ordered_nodes = sorted(
        source_nodes,
        key=lambda node: (
            float(getattr(getattr(node, "position", None), "y", 0.0) or 0.0),
            float(getattr(getattr(node, "position", None), "x", 0.0) or 0.0),
            str(getattr(node, "id", "") or ""),
        ),
    )
    materialized = ordered_nodes[:MAX_TASK_FLOW_PREVIEW_NODES]
    node_ids = {str(getattr(node, "id", "") or "") for node in materialized}
    nodes = tuple(
        TaskFlowPreviewNode(
            node_id=str(node.id),
            spec_id=str(node.spec),
            kind=_SPEC_TO_KIND[str(node.spec)],
            label=_node_label(node),
            x=float(getattr(node.position, "x", 0.0) or 0.0),
            y=float(getattr(node.position, "y", 0.0) or 0.0),
            enabled=bool(getattr(node, "enabled", True)),
        )
        for node in materialized
    )
    source_edges = tuple(
        edge
        for edge in tuple(getattr(project, "edges", ()) or ())
        if str(getattr(edge, "src_node", "") or "") in node_ids
        and str(getattr(edge, "dst_node", "") or "") in node_ids
    )
    ordered_edges = sorted(source_edges, key=lambda edge: str(getattr(edge, "id", "") or ""))
    edges = tuple(
        TaskFlowPreviewEdge(
            edge_id=str(edge.id),
            source_node_id=str(edge.src_node),
            source_port=str(edge.src_port),
            target_node_id=str(edge.dst_node),
            target_port=str(edge.dst_port),
            kind=str(getattr(edge, "kind", "exec") or "exec"),
            enabled=bool(getattr(edge, "enabled", True)),
        )
        for edge in ordered_edges[:MAX_TASK_FLOW_PREVIEW_EDGES]
    )
    return TaskFlowSpatialPreview(
        schema=TASK_FLOW_SPATIAL_PREVIEW_SCHEMA,
        contract=TASK_FLOW_SPATIAL_PREVIEW_CONTRACT,
        project_uid=str(project_uid or ""),
        blueprint_source_identity=str(blueprint_source_identity or ""),
        nodes=nodes,
        edges=edges,
        source_node_count=len(source_nodes),
        source_edge_count=len(source_edges),
        truncated=(
            len(source_nodes) > MAX_TASK_FLOW_PREVIEW_NODES
            or len(source_edges) > MAX_TASK_FLOW_PREVIEW_EDGES
        ),
    )


__all__ = [
    "TASK_FLOW_SPATIAL_PREVIEW_SCHEMA",
    "TASK_FLOW_SPATIAL_PREVIEW_CONTRACT",
    "TaskFlowPreviewNodeKind",
    "TaskFlowPreviewNode",
    "TaskFlowPreviewEdge",
    "TaskFlowSpatialPreview",
    "build_task_flow_spatial_preview",
]
