from __future__ import annotations

"""Explicit extraction of selected Blueprint v2 nodes into one canonical child.

The authoring helper moves ordinary saved Blueprint facts only.  It derives a
canonical interface from graph boundary edges, saves one project-relative child
Blueprint, replaces the selected parent nodes with one pinned
``SubBlueprintInstance`` and validates the resulting parent through the standard
Blueprint validator/compiler.  It never creates a purpose-specific runtime,
second Runner, Qt execution route, or hidden resource copy.
"""

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
from typing import Iterable

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Group,
    BlueprintV2Project,
    BlueprintV2Watcher,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.canonical_authoring_contract import (
    validate_blueprint_definition_document,
)
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.canonical_parent_instance_authoring import (
    CanonicalParentInstanceCreationPlan,
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.typed_resource_composition import (
    typed_resource_domain_identity,
    typed_resources_equivalent,
)
from automation_studio.nodes import NodeRegistry, PortSpec
from automation_studio.nodes.port_compatibility import input_port_accepts_multiple_edges
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan


SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT = (
    "explicit_selected_graph_canonical_child_extraction_v0_1"
)
_STABLE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_NON_ID_RE = re.compile(r"[^A-Za-z0-9_]+")


@dataclass(frozen=True, slots=True)
class SelectedGraphSubBlueprintRequest:
    module_id: str
    display_name: str = "封装子蓝图"

    def validate(self) -> None:
        module_id = str(self.module_id or "").strip()
        if not _STABLE_ID_RE.fullmatch(module_id):
            raise ValueError(
                "module_id must start with an ASCII letter or underscore and contain only "
                "ASCII letters, digits and underscores"
            )
        if not str(self.display_name or "").strip():
            raise ValueError("display_name is required")


@dataclass(frozen=True, slots=True)
class SelectedGraphSubBlueprintExtractionResult:
    child_path: Path
    child_project: BlueprintV2Project
    parent_candidate: BlueprintV2Project
    parent_plan: CanonicalParentInstanceCreationPlan
    selected_node_ids: tuple[str, ...]
    moved_resource_ids: tuple[str, ...]
    incoming_boundary_count: int
    outgoing_boundary_count: int


@dataclass(frozen=True, slots=True)
class SelectedGraphExtractionPreflight:
    eligible: bool
    reason_zh: str = ""
    raw_reason: str = ""
    selected_node_ids: tuple[str, ...] = ()
    incoming_boundary_count: int = 0
    outgoing_boundary_count: int = 0
    moved_resource_count: int = 0


@dataclass(frozen=True, slots=True)
class _BoundaryEndpoint:
    direction: str
    edge_kind: str
    internal_node_id: str
    internal_port_id: str
    port_spec: PortSpec
    interface_port_id: str
    display_name: str


def _clean_id(value: str, *, fallback: str) -> str:
    cleaned = _NON_ID_RE.sub("_", str(value or "")).strip("_")
    if not cleaned:
        cleaned = fallback
    if cleaned[0].isdigit():
        cleaned = f"port_{cleaned}"
    return cleaned


def _unique_id(base: str, occupied: set[str]) -> str:
    candidate = base
    index = 2
    folded = {item.casefold() for item in occupied}
    while candidate.casefold() in folded:
        candidate = f"{base}_{index}"
        index += 1
    occupied.add(candidate)
    return candidate


def _port_for_boundary(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    direction: str,
    node_id: str,
    port_id: str,
    edge_kind: str,
) -> PortSpec:
    node = project.node_map().get(node_id)
    if node is None:
        raise ValueError(f"boundary endpoint references missing node: {node_id}")
    if not registry.has(node.spec):
        raise ValueError(f"boundary endpoint uses unknown NodeSpec: {node.spec}")
    spec = registry.get(node.spec)
    ports = spec.inputs if direction == "input" else spec.outputs
    port = next((item for item in ports if str(item.name) == str(port_id)), None)
    if port is None:
        raise ValueError(
            f"boundary endpoint {node_id}.{port_id} is not a declared {direction} port"
        )
    if str(port.layer) != str(edge_kind):
        raise ValueError(
            f"boundary edge kind {edge_kind!r} does not match {node_id}.{port_id} "
            f"layer {port.layer!r}"
        )
    if str(edge_kind) not in {"exec", "data", "resource"}:
        raise ValueError(
            f"selected-graph extraction does not support boundary edge kind {edge_kind!r}"
        )
    if not bool(getattr(port, "authoring_visible", True)):
        raise ValueError(f"boundary endpoint is not authoring-visible: {node_id}.{port_id}")
    return port


def _boundary_endpoints(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    selected: set[str],
) -> tuple[
    list[BlueprintV2Edge],
    list[BlueprintV2Edge],
    list[BlueprintV2Edge],
    dict[tuple[str, str], _BoundaryEndpoint],
    dict[tuple[str, str], _BoundaryEndpoint],
]:
    internal: list[BlueprintV2Edge] = []
    incoming: list[BlueprintV2Edge] = []
    outgoing: list[BlueprintV2Edge] = []
    incoming_endpoints: dict[tuple[str, str], _BoundaryEndpoint] = {}
    outgoing_endpoints: dict[tuple[str, str], _BoundaryEndpoint] = {}
    occupied_port_ids: set[str] = set()

    for edge in project.edges:
        src_inside = edge.src_node in selected
        dst_inside = edge.dst_node in selected
        if src_inside and dst_inside:
            internal.append(deepcopy(edge))
            continue
        if not src_inside and not dst_inside:
            continue
        if dst_inside:
            incoming.append(edge)
            key = (str(edge.dst_node), str(edge.dst_port))
            if key not in incoming_endpoints:
                port = _port_for_boundary(
                    project,
                    registry,
                    direction="input",
                    node_id=edge.dst_node,
                    port_id=edge.dst_port,
                    edge_kind=edge.kind,
                )
                node = project.node_map()[edge.dst_node]
                base = _clean_id(
                    f"in_{edge.kind}_{edge.dst_node}_{edge.dst_port}",
                    fallback="input",
                )
                interface_port_id = _unique_id(base, occupied_port_ids)
                incoming_endpoints[key] = _BoundaryEndpoint(
                    direction="input",
                    edge_kind=str(edge.kind),
                    internal_node_id=str(edge.dst_node),
                    internal_port_id=str(edge.dst_port),
                    port_spec=port,
                    interface_port_id=interface_port_id,
                    display_name=f"{node.title or node.id} · {port.label or port.name}",
                )
            continue
        outgoing.append(edge)
        key = (str(edge.src_node), str(edge.src_port))
        if key not in outgoing_endpoints:
            port = _port_for_boundary(
                project,
                registry,
                direction="output",
                node_id=edge.src_node,
                port_id=edge.src_port,
                edge_kind=edge.kind,
            )
            node = project.node_map()[edge.src_node]
            base = _clean_id(
                f"out_{edge.kind}_{edge.src_node}_{edge.src_port}",
                fallback="output",
            )
            interface_port_id = _unique_id(base, occupied_port_ids)
            outgoing_endpoints[key] = _BoundaryEndpoint(
                direction="output",
                edge_kind=str(edge.kind),
                internal_node_id=str(edge.src_node),
                internal_port_id=str(edge.src_port),
                port_spec=port,
                interface_port_id=interface_port_id,
                display_name=f"{node.title or node.id} · {port.label or port.name}",
            )

    incoming_counts: dict[tuple[str, str], int] = {}
    for edge in incoming:
        key = (str(edge.dst_node), str(edge.dst_port))
        incoming_counts[key] = incoming_counts.get(key, 0) + 1
    for key, count in incoming_counts.items():
        endpoint = incoming_endpoints[key]
        if count > 1 and not input_port_accepts_multiple_edges(endpoint.port_spec):
            raise ValueError(
                "multiple external edges target a non-multiple selected input: "
                f"{endpoint.internal_node_id}.{endpoint.internal_port_id}"
            )

    return internal, incoming, outgoing, incoming_endpoints, outgoing_endpoints


def _assert_bounded_cycle_control_closure(
    project: BlueprintV2Project,
    selected: set[str],
    internal_edges: Iterable[BlueprintV2Edge],
    outgoing_edges: Iterable[BlueprintV2Edge],
) -> None:
    """Fail closed when a selected bounded loop silently loses recurrence.

    A bounded-cycle gate with ``max_cycles > 1`` is meaningful only when the
    selected control graph either returns to the gate through an enabled exec
    edge or explicitly exports an exec continuation to the parent.  This guard
    prevents a copied/extracted loop from degrading into a one-shot graph that
    the unique Runner would otherwise report as a successful natural terminal.
    """

    enabled_exec = [
        edge
        for edge in internal_edges
        if bool(edge.enabled) and str(edge.kind) == "exec"
    ]
    adjacency: dict[str, list[BlueprintV2Edge]] = {}
    for edge in enabled_exec:
        adjacency.setdefault(str(edge.src_node), []).append(edge)
    external_exec_endpoints = {
        (str(edge.src_node), str(edge.src_port))
        for edge in outgoing_edges
        if bool(edge.enabled) and str(edge.kind) == "exec"
    }
    external_exec_sources = {node_id for node_id, _ in external_exec_endpoints}

    for node in project.nodes:
        if node.id not in selected or not bool(node.enabled):
            continue
        if str(node.spec) != "orchestrator.bounded_cycle_gate":
            continue
        raw_cycles = (node.params or {}).get("max_cycles", 1)
        try:
            max_cycles = int(raw_cycles)
        except (TypeError, ValueError):
            max_cycles = 1
        if max_cycles <= 1:
            continue

        starts = [
            edge.dst_node
            for edge in adjacency.get(str(node.id), [])
            if str(edge.src_port) == "continue"
        ]
        stack = list(starts)
        visited: set[str] = set()
        returned = False
        exported = (str(node.id), "continue") in external_exec_endpoints
        while stack:
            current = str(stack.pop())
            if current in visited:
                continue
            visited.add(current)
            if current in external_exec_sources:
                exported = True
            for edge in adjacency.get(current, []):
                if (
                    str(edge.dst_node) == str(node.id)
                    and str(edge.dst_port) == "exec_in"
                ):
                    returned = True
                    break
                stack.append(str(edge.dst_node))
            if returned:
                break
        if returned or exported:
            continue
        raise ValueError(
            "SELECTED_GRAPH_BOUNDED_CYCLE_REENTRY_MISSING: "
            f"gate {node.id!r} declares max_cycles={max_cycles} but its selected "
            "continue branch has no enabled exec path back to gate.exec_in and no "
            "explicit outgoing exec boundary"
        )


def _derive_extracted_child_settings(
    parent_settings: dict,
    selected_nodes: Iterable,
    internal_edges: Iterable[BlueprintV2Edge],
) -> dict:
    """Preserve explicit execution bounds and derive a bounded-loop floor."""

    result: dict = {}
    raw_parent = dict(parent_settings or {})
    if "max_steps" in raw_parent:
        result["max_steps"] = deepcopy(raw_parent["max_steps"])

    nodes = [item for item in selected_nodes if bool(item.enabled)]
    executable_count = max(1, sum(not str(item.spec).startswith("resource.") for item in nodes))
    closed_gate_cycles: list[int] = []
    enabled_exec = [
        edge
        for edge in internal_edges
        if bool(edge.enabled) and str(edge.kind) == "exec"
    ]
    for node in nodes:
        if str(node.spec) != "orchestrator.bounded_cycle_gate":
            continue
        try:
            cycles = int((node.params or {}).get("max_cycles", 1))
        except (TypeError, ValueError):
            continue
        if cycles <= 1:
            continue
        if any(
            str(edge.dst_node) == str(node.id)
            and str(edge.dst_port) == "exec_in"
            for edge in enabled_exec
        ):
            closed_gate_cycles.append(cycles)
    if closed_gate_cycles:
        derived = sum(cycles * executable_count for cycles in closed_gate_cycles)
        derived += executable_count + 8
        prior = result.get("max_steps")
        if isinstance(prior, int) and not isinstance(prior, bool):
            derived = max(derived, int(prior))
        result["max_steps"] = min(100_000, max(100, int(derived)))
    return result


def _resource_domain_identity(resource) -> tuple[str, str]:
    return typed_resource_domain_identity(resource.resource_type, resource.value)


def _same_resource_facts(left, right) -> bool:
    return typed_resources_equivalent(left, right)


def _canonicalize_selected_resource_aliases(
    project: BlueprintV2Project,
    selected: set[str],
) -> BlueprintV2Project:
    """Collapse exact selected aliases that share one typed domain identity.

    Dependency-closed paste now prevents new collisions.  This extraction-side
    normalization lets an already-open authoring document recover when two
    selected resource nodes point at byte-equivalent records created before the
    fix.  Conflicting payloads remain fail-closed and no resource shared by an
    unselected node is moved or rewritten.
    """

    candidate = deepcopy(project)
    resources_by_id = {str(item.id): item for item in candidate.resources}
    selected_bindings: list[str] = []
    outside_bindings: set[str] = set()
    for node in candidate.nodes:
        if not str(node.spec).startswith("resource."):
            continue
        resource_id = str((node.params or {}).get("resource_id", "") or "").strip()
        if not resource_id:
            continue
        if node.id in selected:
            selected_bindings.append(resource_id)
        else:
            outside_bindings.add(resource_id)

    canonical_by_domain: dict[tuple[str, str], str] = {}
    duplicate_to_canonical: dict[str, str] = {}
    for resource_id in selected_bindings:
        resource = resources_by_id.get(resource_id)
        if resource is None:
            continue
        _identity_key, identity = _resource_domain_identity(resource)
        if not identity:
            continue
        key = (str(resource.resource_type), identity)
        canonical_id = canonical_by_domain.get(key)
        if canonical_id is None:
            canonical_by_domain[key] = resource_id
            continue
        canonical = resources_by_id[canonical_id]
        if not _same_resource_facts(canonical, resource):
            raise ValueError(
                "SELECTED_RESOURCE_DOMAIN_IDENTITY_CONFLICT: "
                f"{key[0]} identity {identity!r} has different payloads in "
                f"resources {canonical_id!r} and {resource_id!r}"
            )
        if resource_id in outside_bindings:
            raise ValueError(
                "SELECTED_RESOURCE_SHARED_ACROSS_BOUNDARY: "
                f"resource {resource_id!r} is also bound by an unselected node"
            )
        duplicate_to_canonical[resource_id] = canonical_id

    if not duplicate_to_canonical:
        return candidate

    for node in candidate.nodes:
        if node.id not in selected or not str(node.spec).startswith("resource."):
            continue
        resource_id = str((node.params or {}).get("resource_id", "") or "").strip()
        if resource_id in duplicate_to_canonical:
            node.params["resource_id"] = duplicate_to_canonical[resource_id]
    candidate.resources = [
        item for item in candidate.resources if item.id not in duplicate_to_canonical
    ]
    return candidate


def _moved_resource_ids(project: BlueprintV2Project, selected: set[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    resources_by_id = {str(item.id): item for item in project.resources}
    for node in project.nodes:
        if node.id not in selected or not str(node.spec).startswith("resource."):
            continue
        resource_id = str((node.params or {}).get("resource_id", "") or "").strip()
        if not resource_id:
            raise ValueError(f"selected resource node {node.id} has no resource_id binding")
        if resource_id not in resources_by_id:
            raise ValueError(
                f"selected resource node {node.id} references missing resource {resource_id!r}"
            )
        if resource_id not in seen:
            seen.add(resource_id)
            result.append(resource_id)
    return tuple(result)


def _normalize_child_positions(
    nodes,
    groups: Iterable[BlueprintV2Group],
) -> tuple[list, list[BlueprintV2Group], Position]:
    copied_nodes = [deepcopy(item) for item in nodes]
    if not copied_nodes:
        return copied_nodes, [deepcopy(item) for item in groups], Position()
    min_x = min(float(item.position.x) for item in copied_nodes)
    min_y = min(float(item.position.y) for item in copied_nodes)
    max_x = max(float(item.position.x) for item in copied_nodes)
    max_y = max(float(item.position.y) for item in copied_nodes)
    for node in copied_nodes:
        node.position.x = float(node.position.x) - min_x
        node.position.y = float(node.position.y) - min_y
    copied_groups = [deepcopy(item) for item in groups]
    by_id = {str(node.id): node for node in copied_nodes}
    pad_x, pad_top, pad_bottom = 40.0, 52.0, 44.0
    approx_node_w, approx_node_h = 224.0, 120.0
    for group in copied_groups:
        members = [by_id[str(nid)] for nid in group.node_ids if str(nid) in by_id]
        if members:
            g_min_x = min(float(n.position.x) for n in members)
            g_min_y = min(float(n.position.y) for n in members)
            g_max_x = max(float(n.position.x) + approx_node_w for n in members)
            g_max_y = max(float(n.position.y) + approx_node_h for n in members)
            group.position.x = g_min_x - pad_x
            group.position.y = g_min_y - pad_top
            group.width = max(260.0, g_max_x - g_min_x + pad_x * 2.0)
            group.height = max(160.0, g_max_y - g_min_y + pad_top + pad_bottom)
        else:
            group.position.x = float(group.position.x) - min_x
            group.position.y = float(group.position.y) - min_y
    return copied_nodes, copied_groups, Position((min_x + max_x) / 2.0, (min_y + max_y) / 2.0)


def _split_groups(
    project: BlueprintV2Project,
    selected: set[str],
) -> tuple[list[BlueprintV2Group], list[BlueprintV2Group]]:
    parent_groups: list[BlueprintV2Group] = []
    child_groups: list[BlueprintV2Group] = []
    for group in project.groups:
        selected_ids = [node_id for node_id in group.node_ids if node_id in selected]
        remaining_ids = [node_id for node_id in group.node_ids if node_id not in selected]
        if selected_ids:
            moved = deepcopy(group)
            moved.node_ids = selected_ids
            child_groups.append(moved)
        if remaining_ids:
            kept = deepcopy(group)
            kept.node_ids = remaining_ids
            parent_groups.append(kept)
    return parent_groups, child_groups


def _split_watchers(
    project: BlueprintV2Project,
    selected: set[str],
) -> tuple[list[BlueprintV2Watcher], list[BlueprintV2Watcher]]:
    parent_watchers: list[BlueprintV2Watcher] = []
    child_watchers: list[BlueprintV2Watcher] = []
    for watcher in project.watchers:
        watch_inside = str(watcher.watch_node or "") in selected
        target_id = str(watcher.target_node or "")
        target_inside = bool(target_id) and target_id in selected
        if watch_inside != target_inside and target_id:
            raise ValueError(
                f"watcher {watcher.id!r} crosses the selected boundary; move both watcher endpoints "
                "or leave both outside"
            )
        if watch_inside:
            child_watchers.append(deepcopy(watcher))
        else:
            parent_watchers.append(deepcopy(watcher))
    return parent_watchers, child_watchers


def _assert_no_parent_contract_binding(project: BlueprintV2Project, selected: set[str]) -> None:
    if project.blueprint_interface is not None:
        for binding in project.blueprint_interface.bindings:
            if str(binding.internal_node_id) in selected:
                raise ValueError(
                    "selected nodes are published by the current Blueprint interface; "
                    "remove or republish that interface binding before extraction"
                )
    if project.project_capability_exports or project.project_capability_imports:
        raise ValueError(
            "selected-graph extraction is not available while project capability exports/imports "
            "are declared; preserve capability contracts explicitly before extracting"
        )
    if project.project_modules:
        selected_owned = {
            node_id
            for item in project.project_modules
            for node_id in getattr(item, "node_ids", ())
            if node_id in selected
        }
        if selected_owned:
            raise ValueError(
                "selected nodes are owned by project_modules; extract at the module boundary instead"
            )


def _interface_definition(
    request: SelectedGraphSubBlueprintRequest,
    incoming: dict[tuple[str, str], _BoundaryEndpoint],
    outgoing: dict[tuple[str, str], _BoundaryEndpoint],
) -> BlueprintInterfaceDefinition:
    ports: list[BlueprintInterfacePort] = []
    bindings: list[BlueprintInterfaceBinding] = []
    for endpoint in [*incoming.values(), *outgoing.values()]:
        port = endpoint.port_spec
        is_input = endpoint.direction == "input"
        ports.append(
            BlueprintInterfacePort(
                interface_port_id=endpoint.interface_port_id,
                display_name=endpoint.display_name,
                direction=endpoint.direction,
                edge_kind=endpoint.edge_kind,
                port_type=str(port.port_type or "any"),
                required=bool(port.required) if is_input else False,
                multiple=bool(port.multiple) if is_input else False,
                default=None,
                description=(
                    "Automatically derived from the explicit selected-graph boundary."
                ),
            )
        )
        bindings.append(
            BlueprintInterfaceBinding(
                interface_port_id=endpoint.interface_port_id,
                internal_node_id=endpoint.internal_node_id,
                internal_port_id=endpoint.internal_port_id,
            )
        )
    definition = BlueprintInterfaceDefinition(
        interface_id=f"{request.module_id}_interface",
        definition_document_id=f"definition.extracted.{request.module_id}",
        revision_or_hash="",
        ports=ports,
        bindings=bindings,
        description=(
            "Explicitly extracted canonical child. Boundary ports are derived from the original "
            "saved Blueprint v2 edges."
        ),
    )
    definition.revision_or_hash = canonical_interface_revision(definition)
    return definition


def _rerouted_parent_edges(
    project: BlueprintV2Project,
    selected: set[str],
    *,
    instance_id: str,
    incoming: list[BlueprintV2Edge],
    outgoing: list[BlueprintV2Edge],
    incoming_endpoints: dict[tuple[str, str], _BoundaryEndpoint],
    outgoing_endpoints: dict[tuple[str, str], _BoundaryEndpoint],
) -> list[BlueprintV2Edge]:
    edges = [
        deepcopy(edge)
        for edge in project.edges
        if edge.src_node not in selected and edge.dst_node not in selected
    ]
    for edge in incoming:
        updated = deepcopy(edge)
        endpoint = incoming_endpoints[(str(edge.dst_node), str(edge.dst_port))]
        updated.dst_node = instance_id
        updated.dst_port = endpoint.interface_port_id
        edges.append(updated)
    for edge in outgoing:
        updated = deepcopy(edge)
        endpoint = outgoing_endpoints[(str(edge.src_node), str(edge.src_port))]
        updated.src_node = instance_id
        updated.src_port = endpoint.interface_port_id
        edges.append(updated)
    return edges


def apply_selected_graph_subblueprint_extraction(
    project: BlueprintV2Project,
    result: SelectedGraphSubBlueprintExtractionResult,
) -> None:
    """Apply the already validated parent candidate as one authoring mutation."""

    candidate = result.parent_candidate
    project.nodes = deepcopy(candidate.nodes)
    project.edges = deepcopy(candidate.edges)
    project.resources = deepcopy(candidate.resources)
    project.groups = deepcopy(candidate.groups)
    project.watchers = deepcopy(candidate.watchers)
    project.subblueprints = deepcopy(candidate.subblueprints)
    project.subblueprint_instances = deepcopy(candidate.subblueprint_instances)


def extract_selected_graph_to_subblueprint(
    parent_project: BlueprintV2Project,
    *,
    parent_path: str | Path,
    registry: NodeRegistry,
    selected_node_ids: Iterable[str],
    request: SelectedGraphSubBlueprintRequest,
) -> SelectedGraphSubBlueprintExtractionResult:
    """Save one canonical child and produce a validated replacement candidate.

    The current root entry node is intentionally not extractable.  Users select
    the downstream graph they want to encapsulate, leaving the root ``Start`` (or
    another parent entry) outside; its crossing edge becomes the child exec input.
    """

    request.validate()
    parent_file = Path(parent_path).resolve(strict=False)
    if not parent_file.name:
        raise ValueError("a saved parent Blueprint path is required")

    ordered_selected: list[str] = []
    seen: set[str] = set()
    node_ids = {str(item.id) for item in parent_project.nodes}
    for raw in selected_node_ids:
        node_id = str(raw or "").strip()
        if not node_id or node_id in seen:
            continue
        if node_id not in node_ids:
            raise ValueError(f"selected node does not exist: {node_id}")
        seen.add(node_id)
        ordered_selected.append(node_id)
    if not ordered_selected:
        raise ValueError("select at least one ordinary Blueprint node to extract")
    selected = set(ordered_selected)
    if str(parent_project.entry_node or "") in selected:
        raise ValueError(
            "the current root entry node cannot be extracted; leave it in the parent and select "
            "the downstream graph"
        )
    _assert_no_parent_contract_binding(parent_project, selected)
    working_parent = _canonicalize_selected_resource_aliases(parent_project, selected)

    internal_edges, incoming_edges, outgoing_edges, incoming_endpoints, outgoing_endpoints = (
        _boundary_endpoints(working_parent, registry, selected)
    )
    _assert_bounded_cycle_control_closure(
        working_parent,
        selected,
        internal_edges,
        outgoing_edges,
    )
    if not incoming_edges:
        raise ValueError(
            "the selected graph has no incoming boundary edge; leave the parent entry/control node "
            "outside the selection"
        )

    moved_resource_ids = _moved_resource_ids(working_parent, selected)
    moved_resource_set = set(moved_resource_ids)
    parent_groups, child_groups = _split_groups(working_parent, selected)
    parent_watchers, child_watchers = _split_watchers(working_parent, selected)
    selected_nodes = [item for item in working_parent.nodes if item.id in selected]
    child_nodes, child_groups, instance_position = _normalize_child_positions(
        selected_nodes,
        child_groups,
    )
    child_resources = [
        deepcopy(item) for item in working_parent.resources if item.id in moved_resource_set
    ]
    interface = _interface_definition(request, incoming_endpoints, outgoing_endpoints)
    child = BlueprintV2Project(
        name=str(request.display_name).strip(),
        entry_node="",
        nodes=child_nodes,
        edges=internal_edges,
        resources=child_resources,
        groups=child_groups,
        watchers=child_watchers,
        blueprint_interface=interface,
        settings=_derive_extracted_child_settings(
            dict(working_parent.settings or {}),
            child_nodes,
            internal_edges,
        ),
        meta={
            "authoring_contract": SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT,
            "extracted_from_parent": str(working_parent.name or ""),
            "explicit_user_migration": True,
            "no_purpose_specific_runtime": True,
            "preserved_internal_node_ids": True,
        },
    )

    # Extracted child definitions are independent Saved Blueprint assets.
    materialize_project_editing_identity(child)

    child_dir = parent_file.parent / "modules"
    child_path = child_dir / f"{request.module_id}.blueprint_v2.json"
    if child_path.exists():
        raise FileExistsError(f"module definition already exists: {child_path}")
    child_dir.mkdir(parents=True, exist_ok=True)
    temp_path = child_path.with_name(f".{child_path.name}.tmp")
    try:
        save_blueprint_v2(child, temp_path)
        reloaded_child = load_blueprint_v2(temp_path)
        validate_blueprint_definition_document(
            reloaded_child,
            registry,
            source_path=temp_path,
        ).require_ok()
        os.replace(temp_path, child_path)

        parent_plan = plan_canonical_parent_instance_creation(
            working_parent,
            parent_path=parent_file,
            child_path=child_path,
            registry=registry,
            reference_id=request.module_id,
            instance_id=f"{request.module_id}_instance",
            display_name=request.display_name,
            position=instance_position,
        )
        candidate = deepcopy(working_parent)
        candidate.nodes = [deepcopy(item) for item in working_parent.nodes if item.id not in selected]
        candidate.resources = [
            deepcopy(item)
            for item in working_parent.resources
            if item.id not in moved_resource_set
        ]
        candidate.groups = parent_groups
        candidate.watchers = parent_watchers
        instance = apply_canonical_parent_instance_creation(candidate, parent_plan)
        candidate.edges = _rerouted_parent_edges(
            working_parent,
            selected,
            instance_id=instance.instance_id,
            incoming=incoming_edges,
            outgoing=outgoing_edges,
            incoming_endpoints=incoming_endpoints,
            outgoing_endpoints=outgoing_endpoints,
        )
        report = validate_blueprint_v2(candidate, registry, source_path=parent_file)
        if not report.ok:
            raise ValueError("\n".join(report.errors))
        compile_blueprint_v2_to_runtime_plan(candidate, registry, source_path=parent_file)
    except Exception:
        if temp_path.exists():
            temp_path.unlink()
        if child_path.exists():
            child_path.unlink()
        raise

    return SelectedGraphSubBlueprintExtractionResult(
        child_path=child_path,
        child_project=child,
        parent_candidate=candidate,
        parent_plan=parent_plan,
        selected_node_ids=tuple(ordered_selected),
        moved_resource_ids=tuple(moved_resource_ids),
        incoming_boundary_count=len(incoming_edges),
        outgoing_boundary_count=len(outgoing_edges),
    )


def suggest_stable_module_id(
    display_name: str = "",
    *,
    hint_id: str = "",
    parent_project: BlueprintV2Project | None = None,
    parent_path: str | Path | None = None,
    fallback: str = "extracted_module",
) -> str:
    """Derive a stable ASCII-legal module_id from display name or group hint."""
    occupied: set[str] = set()
    if parent_project is not None:
        for ref in parent_project.subblueprints:
            if ref.id:
                occupied.add(str(ref.id))
        for inst in parent_project.subblueprint_instances:
            if inst.instance_id:
                occupied.add(str(inst.instance_id))
    if parent_path is not None:
        modules_dir = Path(parent_path).resolve(strict=False).parent / "modules"
        if modules_dir.is_dir():
            for file in modules_dir.glob("*.blueprint_v2.json"):
                stem = file.name[:-len(".blueprint_v2.json")]
                if stem:
                    occupied.add(stem)

    def _ascii_slug(raw: str) -> str:
        text = _NON_ID_RE.sub("_", str(raw or "")).strip("_").lower()
        for prefix in ("grp_", "group_"):
            if text.startswith(prefix) and len(text) > len(prefix):
                text = text[len(prefix):].lstrip("_")
        return text

    slug = _ascii_slug(display_name)
    if not slug or slug.isdigit():
        hint_slug = _ascii_slug(hint_id)
        if hint_slug and not hint_slug.isdigit():
            slug = hint_slug
    if not slug or slug.isdigit():
        seed = str(display_name or hint_id or fallback).strip()
        digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:6]
        slug = f"sub_{digest}"
    if slug[0].isdigit():
        slug = f"sub_{slug}"
    if not _STABLE_ID_RE.fullmatch(slug):
        slug = fallback
    return _unique_id(slug, occupied)


def format_extraction_error_zh(exc: Exception | str) -> str:
    """Translate canonical extraction boundary/validation errors into clear Chinese."""
    raw = str(exc or "").strip()
    lower = raw.lower()
    if not raw:
        return "无法封装子蓝图：未知校验错误。"
    if "module_id must start with an ascii letter" in lower:
        return "模块 ID 必须以英文字母或下划线开头，且仅包含英文字母、数字和下划线。"
    if "display_name is required" in lower:
        return "请填写子蓝图显示名称。"
    if "a saved parent blueprint path is required" in lower:
        return "请先保存当前父蓝图，再执行封装子蓝图操作。"
    if "select at least one ordinary blueprint node" in lower:
        return "没有可封装的普通节点；请至少选择或包含一个普通节点。"
    if "selected node does not exist:" in lower:
        return f"所选范围包含不存在的节点（{raw}）。"
    if "the current root entry node cannot be extracted" in lower:
        return "无法封装：当前范围包含根入口节点。请将根入口节点留在父蓝图中，只封装下游节点。"
    if "published by the current blueprint interface" in lower:
        return "无法封装：所选节点已绑定到当前蓝图的公开 Canonical 接口；请先解除或重新调整接口绑定。"
    if "project capability exports/imports" in lower:
        return "无法封装：当前父蓝图已声明 Project Capability 导出/导入契约，请先显式处理能力契约后再提取。"
    if "owned by project_modules" in lower:
        return "无法封装：所选节点归属于已有 project_modules 边界，请在模块边界执行提取。"
    if "selected_resource_domain_identity_conflict" in lower:
        return f"无法封装：所选资源节点存在同域身份冲突且配置不一致，无法合并（{raw}）。"
    if "selected_resource_shared_across_boundary" in lower:
        return f"无法封装：所选资源节点对应的资源同时被分组外的节点使用，不能单方面移入子蓝图（{raw}）。"
    if "has no resource_id binding" in lower:
        return f"无法封装：所选资源节点未绑定具体资源 ID（{raw}）。"
    if "references missing resource" in lower:
        return f"无法封装：所选资源节点引用了缺失的资源定义（{raw}）。"
    if "does not support boundary edge kind" in lower:
        return f"无法封装：跨边界连线包含当前不支持的类型（仅支持 exec/data/resource 跨边界，{raw}）。"
    if "is not authoring-visible" in lower:
        return f"无法封装：跨边界端口不可用于作者化连接（{raw}）。"
    if "multiple external edges target a non-multiple selected input" in lower:
        return f"无法封装：多条外部连线汇入同一个不支持多连线的内部输入端口（{raw}）。"
    if "selected_graph_bounded_cycle_reentry_missing" in lower:
        return f"无法封装：有界循环闸门在所选范围内缺少回环路径或外部继续出口，不能静默退化为单次执行（{raw}）。"
    if "the selected graph has no incoming boundary edge" in lower:
        return "无法封装：所选范围没有任何来自外部的进入连线，无法生成子蓝图入口；请保留上游入口或触发节点在分组外。"
    if "watcher" in lower and "crosses the selected boundary" in lower:
        return f"无法封装：存在跨边界的全局 Watcher（监控节点与目标节点分处分组内外），请把两端同时放入或同时留在分组外（{raw}）。"
    if "module definition already exists" in lower:
        return f"无法封装：目标子蓝图文件已存在，请更换模块 ID（{raw}）。"
    return f"无法封装为正式子蓝图：{raw}"


def preflight_selected_graph_subblueprint_extraction(
    parent_project: BlueprintV2Project,
    *,
    parent_path: str | Path | None,
    registry: NodeRegistry,
    selected_node_ids: Iterable[str],
) -> SelectedGraphExtractionPreflight:
    """Run canonical boundary & ownership eligibility checks without writing any file."""
    if parent_path is None or not str(parent_path).strip():
        return SelectedGraphExtractionPreflight(
            eligible=False,
            reason_zh="请先保存当前父蓝图，再在项目 modules/ 目录封装正式子蓝图。",
            raw_reason="a saved parent Blueprint path is required",
        )
    try:
        ordered_selected: list[str] = []
        seen: set[str] = set()
        node_ids = {str(item.id) for item in parent_project.nodes}
        for raw in selected_node_ids:
            node_id = str(raw or "").strip()
            if not node_id or node_id in seen:
                continue
            if node_id not in node_ids:
                raise ValueError(f"selected node does not exist: {node_id}")
            seen.add(node_id)
            ordered_selected.append(node_id)
        if not ordered_selected:
            raise ValueError("select at least one ordinary Blueprint node to extract")
        selected = set(ordered_selected)
        if str(parent_project.entry_node or "") in selected:
            raise ValueError(
                "the current root entry node cannot be extracted; leave it in the parent and select "
                "the downstream graph"
            )
        _assert_no_parent_contract_binding(parent_project, selected)
        working_parent = _canonicalize_selected_resource_aliases(parent_project, selected)
        internal_edges, incoming_edges, outgoing_edges, _in_ep, _out_ep = _boundary_endpoints(
            working_parent, registry, selected
        )
        _assert_bounded_cycle_control_closure(
            working_parent,
            selected,
            internal_edges,
            outgoing_edges,
        )
        if not incoming_edges:
            raise ValueError(
                "the selected graph has no incoming boundary edge; leave the parent entry/control node "
                "outside the selection"
            )
        moved_resources = _moved_resource_ids(working_parent, selected)
        _split_watchers(working_parent, selected)
    except Exception as exc:
        return SelectedGraphExtractionPreflight(
            eligible=False,
            reason_zh=format_extraction_error_zh(exc),
            raw_reason=str(exc),
        )
    return SelectedGraphExtractionPreflight(
        eligible=True,
        selected_node_ids=tuple(ordered_selected),
        incoming_boundary_count=len(incoming_edges),
        outgoing_boundary_count=len(outgoing_edges),
        moved_resource_count=len(moved_resources),
    )


__all__ = [
    "SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT",
    "SelectedGraphSubBlueprintRequest",
    "SelectedGraphSubBlueprintExtractionResult",
    "SelectedGraphExtractionPreflight",
    "apply_selected_graph_subblueprint_extraction",
    "extract_selected_graph_to_subblueprint",
    "format_extraction_error_zh",
    "preflight_selected_graph_subblueprint_extraction",
    "suggest_stable_module_id",
]
