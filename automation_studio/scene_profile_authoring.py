from __future__ import annotations

"""Headless Blueprint-v2 authoring seam for SceneState profile attachment.

The Qt workbench already supports attaching saved perception/profile resources to
an existing SceneStateSource through ordinary Resource NodeSpecs and resource
edges.  This module exposes the same product-level operation without Qt so other
product surfaces can reuse the formal graph authoring path instead of hand
editing Blueprint JSON.

It has no RuntimePlan, Runner, capture, model-loading, inference, or input
authority.  Existing occupied profile ports are fail-closed: callers must make
replacement an explicit separate operation.
"""

from dataclasses import dataclass
import re
from typing import Any, Mapping

from automation_studio.blueprint_v2.models import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    Position,
)
from automation_studio.nodes.port_compatibility import validate_new_authoring_connection
from automation_studio.nodes.registry import NodeRegistry


SCENE_PROFILE_AUTHORING_SCHEMA = "scene_profile_attachment_v0_1"
SCENE_PROFILE_AUTHORING_CONTRACT = (
    "saved_blueprint_scene_state_profile_resource_nodespec_resource_edge_"
    "portspec_compatibility_no_silent_replacement_no_runtime_authority_v0_1"
)

RESOURCE_NODE_SPEC_BY_PROFILE_TYPE = {
    "observer_profile": "resource.observer_profile",
    "evidence_resolution_profile": "resource.evidence_resolution_profile",
    "evidence_fusion_profile": "resource.evidence_fusion_profile",
    "temporal_scene_profile": "resource.temporal_scene_profile",
    "scene_context_classifier_profile": "resource.scene_context_classifier_profile",
}


class SceneProfileAuthoringError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


@dataclass(frozen=True)
class SceneProfileAttachment:
    scene_node_id: str
    resource_id: str
    resource_type: str
    resource_node_id: str
    resource_node_spec: str
    src_port: str
    dst_port: str
    edge_id: str
    reused_reference_node: bool
    reused_edge: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCENE_PROFILE_AUTHORING_SCHEMA,
            "contract": SCENE_PROFILE_AUTHORING_CONTRACT,
            "scene_node_id": self.scene_node_id,
            "resource_id": self.resource_id,
            "resource_type": self.resource_type,
            "resource_node_id": self.resource_node_id,
            "resource_node_spec": self.resource_node_spec,
            "src_port": self.src_port,
            "dst_port": self.dst_port,
            "edge_id": self.edge_id,
            "reused_reference_node": self.reused_reference_node,
            "reused_edge": self.reused_edge,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "model_load_authority": False,
            "input_authority": False,
        }


def _slug(value: str, *, fallback: str = "resource") -> str:
    text = re.sub(r"[^0-9A-Za-z_]+", "_", str(value or "")).strip("_")
    return text[:80] or fallback


def _unique_id(existing: set[str], base: str) -> str:
    candidate = _slug(base)
    if candidate not in existing:
        return candidate
    index = 2
    while f"{candidate}_{index}" in existing:
        index += 1
    return f"{candidate}_{index}"


def _resource(project: BlueprintV2Project, resource_id: str) -> Any:
    matches = [
        item
        for item in list(project.resources or [])
        if str(getattr(item, "id", "") or "") == str(resource_id)
    ]
    if len(matches) != 1:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_RESOURCE_REQUIRED",
            f"resource_id={resource_id!r}; matched={len(matches)}",
        )
    return matches[0]


def attach_scene_profile_resource(
    project: BlueprintV2Project,
    *,
    resource_id: str,
    registry: NodeRegistry,
    scene_node_id: str = "",
    reference_position: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Attach one formal saved profile resource to one SceneStateSource.

    This mutates only the supplied BlueprintV2Project authoring graph.  It never
    compiles or runs the project and never replaces an occupied destination port.
    """

    resource_id = str(resource_id or "").strip()
    if not resource_id:
        raise SceneProfileAuthoringError("SCENE_PROFILE_RESOURCE_ID_REQUIRED")

    resource = _resource(project, resource_id)
    resource_type = str(getattr(resource, "resource_type", "") or "")
    resource_spec_id = RESOURCE_NODE_SPEC_BY_PROFILE_TYPE.get(resource_type, "")
    if not resource_spec_id:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_RESOURCE_TYPE_UNSUPPORTED",
            resource_type,
        )

    scene_nodes = [
        node
        for node in list(project.nodes or [])
        if bool(getattr(node, "enabled", True))
        and str(getattr(node, "spec", "") or "") == "orchestrator.scene_state_source"
        and (
            not str(scene_node_id or "").strip()
            or str(getattr(node, "id", "") or "") == str(scene_node_id).strip()
        )
    ]
    if len(scene_nodes) != 1:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_SCENE_STATE_SOURCE_REQUIRED",
            f"scene_node_id={scene_node_id!r}; matched={len(scene_nodes)}",
        )
    scene_node = scene_nodes[0]

    try:
        scene_spec = registry.get(scene_node.spec)
        resource_spec = registry.get(resource_spec_id)
    except Exception as exc:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_NODESPEC_REQUIRED",
            f"{type(exc).__name__}:{exc}",
        ) from exc

    compatible_pairs = []
    for output_port in resource_spec.outputs:
        if str(getattr(output_port, "layer", "") or "") != "resource":
            continue
        for input_port in scene_spec.inputs:
            if str(getattr(input_port, "layer", "") or "") != "resource":
                continue
            compatibility = validate_new_authoring_connection(output_port, input_port)
            if compatibility.ok:
                compatible_pairs.append((output_port, input_port))
    if len(compatible_pairs) != 1:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_PORT_COMPATIBILITY_AMBIGUOUS",
            f"resource_type={resource_type!r}; matched={len(compatible_pairs)}",
        )
    output_port, input_port = compatible_pairs[0]

    existing_refs = [
        node
        for node in list(project.nodes or [])
        if bool(getattr(node, "enabled", True))
        and str(getattr(node, "spec", "") or "") == resource_spec.spec_id
        and str(dict(getattr(node, "params", {}) or {}).get("resource_id", "") or "")
        == resource_id
    ]
    if len(existing_refs) > 1:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_DUPLICATE_RESOURCE_REFERENCE",
            f"resource_id={resource_id!r}; matched={len(existing_refs)}",
        )

    occupied = [
        edge
        for edge in list(project.edges or [])
        if bool(getattr(edge, "enabled", True))
        and str(getattr(edge, "kind", "") or "") == "resource"
        and str(getattr(edge, "dst_node", "") or "") == str(scene_node.id)
        and str(getattr(edge, "dst_port", "") or "") == str(input_port.name)
    ]

    if existing_refs:
        resource_node = existing_refs[0]
        same_edges = [
            edge
            for edge in occupied
            if str(getattr(edge, "src_node", "") or "") == str(resource_node.id)
            and str(getattr(edge, "src_port", "") or "") == str(output_port.name)
        ]
        if len(same_edges) == 1 and len(occupied) == 1:
            attachment = SceneProfileAttachment(
                scene_node_id=str(scene_node.id),
                resource_id=resource_id,
                resource_type=resource_type,
                resource_node_id=str(resource_node.id),
                resource_node_spec=str(resource_spec.spec_id),
                src_port=str(output_port.name),
                dst_port=str(input_port.name),
                edge_id=str(same_edges[0].id),
                reused_reference_node=True,
                reused_edge=True,
            )
            return attachment.to_dict()
        if occupied:
            raise SceneProfileAuthoringError(
                "SCENE_PROFILE_DESTINATION_OCCUPIED",
                f"{scene_node.id}.{input_port.name}",
            )
    elif occupied:
        raise SceneProfileAuthoringError(
            "SCENE_PROFILE_DESTINATION_OCCUPIED",
            f"{scene_node.id}.{input_port.name}",
        )

    reused_reference_node = bool(existing_refs)
    if existing_refs:
        resource_node = existing_refs[0]
    else:
        node_ids = {str(getattr(node, "id", "") or "") for node in list(project.nodes or [])}
        params = dict(resource_spec.param_defaults())
        params["resource_id"] = resource_id
        if reference_position is None:
            x = float(getattr(getattr(scene_node, "position", None), "x", 0.0)) - 320.0
            y = float(getattr(getattr(scene_node, "position", None), "y", 0.0)) + 160.0
        else:
            x, y = float(reference_position[0]), float(reference_position[1])
        resource_node = BlueprintV2Node(
            id=_unique_id(node_ids, f"{resource_id}_ref"),
            spec=str(resource_spec.spec_id),
            title=str(getattr(resource_spec, "label", "") or resource_type),
            position=Position(x, y),
            params=params,
            note=f"Formal resource reference: {resource_id}",
        )
        project.nodes.append(resource_node)

    edge_ids = {str(getattr(edge, "id", "") or "") for edge in list(project.edges or [])}
    edge = BlueprintV2Edge(
        id=_unique_id(
            edge_ids,
            f"{resource_node.id}_to_{scene_node.id}_{input_port.name}",
        ),
        kind="resource",
        src_node=str(resource_node.id),
        src_port=str(output_port.name),
        dst_node=str(scene_node.id),
        dst_port=str(input_port.name),
        enabled=True,
        label="",
        note="",
    )
    project.edges.append(edge)

    return SceneProfileAttachment(
        scene_node_id=str(scene_node.id),
        resource_id=resource_id,
        resource_type=resource_type,
        resource_node_id=str(resource_node.id),
        resource_node_spec=str(resource_spec.spec_id),
        src_port=str(output_port.name),
        dst_port=str(input_port.name),
        edge_id=str(edge.id),
        reused_reference_node=reused_reference_node,
        reused_edge=False,
    ).to_dict()


def scene_profile_authoring_authority_facts() -> dict[str, bool]:
    return {
        "ordinary_blueprint_resource_node_authoring": True,
        "ordinary_resource_edge_authoring": True,
        "portspec_compatibility_required": True,
        "silent_replacement_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "model_load_authority": False,
        "input_authority": False,
    }


__all__ = [
    "SCENE_PROFILE_AUTHORING_SCHEMA",
    "SCENE_PROFILE_AUTHORING_CONTRACT",
    "RESOURCE_NODE_SPEC_BY_PROFILE_TYPE",
    "SceneProfileAttachment",
    "SceneProfileAuthoringError",
    "attach_scene_profile_resource",
    "scene_profile_authoring_authority_facts",
]
